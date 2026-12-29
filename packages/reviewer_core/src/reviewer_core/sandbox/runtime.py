"""Pluggable WorkspaceRuntime abstraction + DockerIsolatedPodRuntime (BaseSandbox), OpenSandboxRuntime, and LocalWorktreeRuntime."""

from __future__ import annotations

import abc
import asyncio
import contextlib
import io
import logging
import os
import posixpath
import subprocess
import tarfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import docker
from deepagents.backends.protocol import (
    ExecuteResponse,
    FileDownloadResponse,
    FileUploadResponse,
)
from deepagents.backends.sandbox import BaseSandbox
from docker.errors import NotFound
from pack_sdk.models import SidecarProfileSpec

logger = logging.getLogger(__name__)

# Environment keys strictly forbidden from ever entering any sandbox container or subprocess
FORBIDDEN_SANDBOX_ENV_SUBSTRINGS = (
    "GITHUB",
    "OAUTH",
    "TOKEN",
    "SECRET",
    "API_KEY",
    "SUB2API",
    "DATABASE_URL",
    "POSTGRES",
    "LANGSMITH",
    "LANGFUSE",
    "AWS_",
)


def sanitize_sandbox_env(extra_env: dict[str, str] | None = None) -> dict[str, str]:
    """Build a strictly whitelisted sandbox environment with zero credentials or secrets."""
    safe: dict[str, str] = {
        "PATH": "/usr/local/go1.20/bin:/go/bin:/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin",
        "HOME": "/home/reviewer",
        "LANG": "C.UTF-8",
        "GOPROXY": "https://proxy.golang.org,direct",
    }
    for key, val in (extra_env or {}).items():
        upper = key.upper()
        if any(bad in upper for bad in FORBIDDEN_SANDBOX_ENV_SUBSTRINGS):
            logger.warning("Refused to inject sensitive env var %s into sandbox", key)
            continue
        safe[key] = str(val)
    return safe


@dataclass(slots=True)
class SandboxHandle:
    """Runtime identifiers for a provisioned PR workspace."""

    workspace_id: str
    driver: str
    worktree_path: Path
    container_id: str | None = None
    pause_container_id: str | None = None
    active_sidecars: list[dict[str, Any]] = field(default_factory=list)


class DockerPodSandbox(BaseSandbox):
    """DeepAgents BaseSandbox backed by a hardened per-PR Docker container sharing an isolated Pod network."""

    def __init__(
        self,
        *,
        client: docker.DockerClient,
        container_id: str,
        workspace_id: str,
        default_timeout: int = 300,
    ) -> None:
        self._client = client
        self._container_id = container_id
        self._workspace_id = workspace_id
        self._default_timeout = default_timeout

    @property
    def id(self) -> str:
        return f"docker-pod:{self._workspace_id}:{self._container_id[:12]}"

    def execute(self, command: str, *, timeout: int | None = None) -> ExecuteResponse:
        effective_timeout = timeout if timeout is not None else self._default_timeout
        container = self._client.containers.get(self._container_id)
        wrapped_cmd = ["timeout", "-k", "5", str(effective_timeout), "sh", "-c", command]
        try:
            exit_code, output = container.exec_run(
                wrapped_cmd,
                workdir="/workspace/repo",
                demux=False,
            )
            text = output.decode("utf-8", errors="replace") if isinstance(output, bytes) else str(output or "")
            truncated = False
            if len(text) > 48_000:
                text = (
                    text[:32_000]
                    + f"\n...[{len(text) - 44_000} chars omitted; use grep or read_file(offset, limit) for targeted inspection]...\n"
                    + text[-12_000:]
                )
                truncated = True
            return ExecuteResponse(output=text, exit_code=exit_code, truncated=truncated)
        except Exception as exc:
            return ExecuteResponse(output=f"Sandbox execution error: {exc}", exit_code=1, truncated=False)

    def upload_files(self, files: list[tuple[str, bytes]]) -> list[FileUploadResponse]:
        container = self._client.containers.get(self._container_id)
        responses: list[FileUploadResponse] = []
        for path, content in files:
            if not path.startswith("/"):
                responses.append(FileUploadResponse(path=path, error="invalid_path"))
                continue
            parent_dir = posixpath.dirname(path) or "/"
            filename = posixpath.basename(path)
            container.exec_run(["mkdir", "-p", parent_dir])
            buf = io.BytesIO()
            with tarfile.open(fileobj=buf, mode="w") as tar:
                info = tarfile.TarInfo(name=filename)
                info.size = len(content)
                tar.addfile(info, io.BytesIO(content))
            buf.seek(0)
            container.put_archive(parent_dir, buf.read())
            responses.append(FileUploadResponse(path=path, error=None))
        return responses

    def download_files(self, paths: list[str]) -> list[FileDownloadResponse]:
        container = self._client.containers.get(self._container_id)
        responses: list[FileDownloadResponse] = []
        for path in paths:
            if not path.startswith("/"):
                responses.append(FileDownloadResponse(path=path, content=None, error="invalid_path"))
                continue
            try:
                stream, _ = container.get_archive(path)
                raw_tar = b"".join(stream)
                with tarfile.open(fileobj=io.BytesIO(raw_tar), mode="r:*") as tar:
                    member = next((m for m in tar.getmembers() if m.isfile()), None)
                    if member is None:
                        responses.append(FileDownloadResponse(path=path, content=None, error="is_directory"))
                        continue
                    extracted = tar.extractfile(member)
                    data = extracted.read() if extracted else b""
                    responses.append(FileDownloadResponse(path=path, content=data, error=None))
            except NotFound:
                responses.append(FileDownloadResponse(path=path, content=None, error="file_not_found"))
            except Exception as exc:
                responses.append(FileDownloadResponse(path=path, content=None, error=str(exc)))
        return responses


class LocalWorktreeSandbox(BaseSandbox):
    """Sanitized local worktree sandbox fallback implementing BaseSandbox (zero secrets in env)."""

    def __init__(
        self,
        *,
        workspace_id: str,
        worktree_path: Path,
        extra_env: dict[str, str] | None = None,
        default_timeout: int = 180,
    ) -> None:
        self._workspace_id = workspace_id
        self._worktree_path = worktree_path
        self._env = sanitize_sandbox_env(extra_env)
        self._default_timeout = default_timeout

    @property
    def id(self) -> str:
        return f"local-worktree:{self._workspace_id}"

    def _resolve_local(self, virtual_path: str) -> Path:
        clean = virtual_path.lstrip("/")
        if clean.startswith("workspace/repo/"):
            clean = clean.removeprefix("workspace/repo/")
        elif clean == "workspace/repo":
            clean = ""
        resolved = (self._worktree_path / clean).resolve()
        root = self._worktree_path.resolve()
        if resolved != root and root not in resolved.parents:
            raise PermissionError(f"Path traversal denied outside worktree: {virtual_path}")
        return resolved

    def execute(self, command: str, *, timeout: int | None = None) -> ExecuteResponse:
        effective_timeout = timeout if timeout is not None else self._default_timeout
        try:
            proc = subprocess.run(
                ["sh", "-c", command],
                cwd=str(self._worktree_path),
                env=self._env,
                capture_output=True,
                text=True,
                timeout=effective_timeout,
                check=False,
            )
            combined = proc.stdout + (f"\n<stderr>\n{proc.stderr}" if proc.stderr else "")
            return ExecuteResponse(output=combined, exit_code=proc.returncode, truncated=False)
        except subprocess.TimeoutExpired as exc:
            stdout_s = exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
            stderr_s = exc.stderr.decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
            out = stdout_s + stderr_s
            return ExecuteResponse(
                output=f"Command timed out after {effective_timeout}s\n{out}",
                exit_code=124,
                truncated=False,
            )

    def upload_files(self, files: list[tuple[str, bytes]]) -> list[FileUploadResponse]:
        responses: list[FileUploadResponse] = []
        for path, content in files:
            try:
                target = self._resolve_local(path)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(content)
                responses.append(FileUploadResponse(path=path, error=None))
            except PermissionError:
                responses.append(FileUploadResponse(path=path, error="permission_denied"))
            except Exception as exc:
                responses.append(FileUploadResponse(path=path, error=str(exc)))
        return responses

    def download_files(self, paths: list[str]) -> list[FileDownloadResponse]:
        responses: list[FileDownloadResponse] = []
        for path in paths:
            try:
                target = self._resolve_local(path)
                if not target.exists():
                    responses.append(FileDownloadResponse(path=path, content=None, error="file_not_found"))
                elif target.is_dir():
                    responses.append(FileDownloadResponse(path=path, content=None, error="is_directory"))
                else:
                    responses.append(FileDownloadResponse(path=path, content=target.read_bytes(), error=None))
            except PermissionError:
                responses.append(FileDownloadResponse(path=path, content=None, error="permission_denied"))
            except Exception as exc:
                responses.append(FileDownloadResponse(path=path, content=None, error=str(exc)))
        return responses


class WorkspaceRuntime(abc.ABC):
    """Abstract runtime interface supporting Docker Isolated-Pod, Alibaba OpenSandbox, and Local fallback."""

    driver_name: str

    @abc.abstractmethod
    def provision(
        self,
        *,
        workspace_id: str,
        worktree_path: Path,
        image: str,
        companion_mounts: dict[str, str] | None = None,
        extra_env: dict[str, str] | None = None,
        mem_limit: str | None = None,
        nano_cpus: int | None = None,
        pids_limit: int | None = None,
        network_mode: str | None = None,
    ) -> SandboxHandle: ...

    @abc.abstractmethod
    def get_sandbox_backend(self, handle: SandboxHandle) -> BaseSandbox: ...

    @abc.abstractmethod
    def start_sidecar_profile(self, handle: SandboxHandle, profile: SidecarProfileSpec) -> list[dict[str, Any]]: ...

    @abc.abstractmethod
    def run_chaos_action(self, handle: SandboxHandle, service_name: str, action: str) -> str: ...

    @abc.abstractmethod
    def stop_sidecars(self, handle: SandboxHandle) -> None: ...

    @abc.abstractmethod
    def suspend(self, handle: SandboxHandle) -> None: ...

    @abc.abstractmethod
    def resume(self, handle: SandboxHandle) -> None: ...

    @abc.abstractmethod
    def destroy(self, handle: SandboxHandle) -> None: ...


_CLOUD_METADATA_BLOCK_HOSTS: dict[str, str] = {
    "metadata.google.internal": "127.0.0.1",
    "metadata": "127.0.0.1",
    "instance-data": "127.0.0.1",
}


def build_docker_pause_run_kwargs(
    *,
    workspace_id: str,
    network_mode: str | None = None,
) -> dict[str, Any]:
    """Build hardened Docker `containers.run` kwargs for the per-PR pause network namespace holder.

    - `network_mode == "none"`: 100% air-gapped (zero outbound internet, LAN, or metadata access).
    - `network_mode == "bridge"` (default): normal isolated bridge with cloud metadata hostnames blackholed.
    """
    effective_net = (network_mode or "bridge").strip().lower()
    if effective_net not in {"bridge", "none"}:
        effective_net = "bridge"

    kwargs: dict[str, Any] = {
        "command": ["sleep", "infinity"],
        "name": f"deepreviewer-pause-{workspace_id[:16]}",
        "detach": True,
        "cap_drop": ["ALL"],
        "security_opt": ["no-new-privileges:true"],
        "mem_limit": "64m",
        "pids_limit": 32,
        "labels": {
            "deepreviewer.workspace_id": workspace_id,
            "deepreviewer.role": "pause",
            "deepreviewer.network_mode": effective_net,
        },
    }
    if effective_net == "none":
        kwargs["network_mode"] = "none"
    else:
        kwargs["extra_hosts"] = dict(_CLOUD_METADATA_BLOCK_HOSTS)
    return kwargs


class DockerIsolatedPodRuntime(WorkspaceRuntime):
    """Lightweight, hardened Docker Isolated-Pod runtime (shared per-PR 127.0.0.1 namespace, zero docker.sock)."""

    driver_name = "docker_isolated_pod"

    def __init__(
        self,
        *,
        docker_host: str = "",
        oci_runtime: str = "",
        pause_image: str = "alpine:3.20",
        fallback_image: str = "python:3.12-slim",
    ) -> None:
        self._docker_host = docker_host
        self._oci_runtime = oci_runtime
        self._pause_image = pause_image
        self._fallback_image = fallback_image
        self._client: docker.DockerClient | None = None

    def _get_client(self) -> docker.DockerClient:
        if self._client is None:
            if self._docker_host:
                self._client = docker.DockerClient(base_url=self._docker_host)
            else:
                orb_sock = Path.home() / ".orbstack/run/docker.sock"
                if not os.environ.get("DOCKER_HOST") and orb_sock.exists():
                    self._client = docker.DockerClient(base_url=f"unix://{orb_sock}")
                else:
                    self._client = docker.from_env()
        return self._client

    def _ensure_image(self, image: str) -> str:
        client = self._get_client()
        try:
            client.images.get(image)
            return image
        except NotFound:
            try:
                logger.info("Pulling sandbox image %s ...", image)
                client.images.pull(image)
                return image
            except Exception:
                logger.warning("Image %s unavailable; falling back to %s", image, self._fallback_image)
                client.images.pull(self._fallback_image)
                return self._fallback_image

    def provision(
        self,
        *,
        workspace_id: str,
        worktree_path: Path,
        image: str,
        companion_mounts: dict[str, str] | None = None,
        extra_env: dict[str, str] | None = None,
        mem_limit: str | None = None,
        nano_cpus: int | None = None,
        pids_limit: int | None = None,
        network_mode: str | None = None,
    ) -> SandboxHandle:
        client = self._get_client()
        pause_img = self._ensure_image(self._pause_image)
        ws_img = self._ensure_image(image)
        safe_env = sanitize_sandbox_env(extra_env)

        # 1. Create per-PR isolated network namespace holder (no host ports -> zero port collisions across parallel PRs)
        pause_kwargs = build_docker_pause_run_kwargs(
            workspace_id=workspace_id,
            network_mode=network_mode,
        )
        pause = client.containers.run(pause_img, **pause_kwargs)

        # 2. Mount PR worktree + git worktree common mirror dir (ro) + optional companion repos (NEVER mount docker.sock!)
        resolved_wt = worktree_path.resolve()
        volumes: dict[str, dict[str, str]] = {
            str(resolved_wt): {"bind": "/workspace/repo", "mode": "rw"},
            "deepreviewer-gomodcache": {"bind": "/go/pkg/mod", "mode": "rw"},
        }
        dot_git = resolved_wt / ".git"
        if dot_git.is_file():
            try:
                first_line = dot_git.read_text(encoding="utf-8", errors="ignore").splitlines()[0].strip()
                if first_line.startswith("gitdir:"):
                    gitdir_path = Path(first_line.split(":", 1)[1].strip())
                    # Mount parent bare mirror repo read-only at identical path so `git status/diff/log` work inside container
                    mirror_root = (
                        gitdir_path.parent.parent
                        if gitdir_path.parent.name == "worktrees"
                        else gitdir_path.parent
                    )
                    if mirror_root.exists():
                        volumes[str(mirror_root)] = {"bind": str(mirror_root), "mode": "ro"}
            except Exception as exc:
                logger.debug("Could not resolve worktree gitdir mount: %s", exc)

        safe_env.setdefault("GIT_CONFIG_COUNT", "1")
        safe_env.setdefault("GIT_CONFIG_KEY_0", "safe.directory")
        safe_env.setdefault("GIT_CONFIG_VALUE_0", "*")

        for host_path, container_mount in (companion_mounts or {}).items():
            if Path(host_path).exists():
                volumes[str(Path(host_path).resolve())] = {"bind": container_mount, "mode": "ro"}

        run_kwargs: dict[str, Any] = {
            "command": ["sleep", "infinity"],
            "name": f"deepreviewer-ws-{workspace_id[:16]}",
            "detach": True,
            "network_mode": f"container:{pause.id}",
            "volumes": volumes,
            "environment": safe_env,
            "working_dir": "/workspace/repo",
            "cap_drop": ["ALL"],
            "security_opt": ["no-new-privileges:true"],
            "mem_limit": mem_limit or "1536m",
            "nano_cpus": nano_cpus or 1_500_000_000,
            "pids_limit": pids_limit or 256,
            "labels": {"deepreviewer.workspace_id": workspace_id, "deepreviewer.role": "workspace"},
        }
        if self._oci_runtime:
            run_kwargs["runtime"] = self._oci_runtime

        ws_container = client.containers.run(ws_img, **run_kwargs)
        return SandboxHandle(
            workspace_id=workspace_id,
            driver=self.driver_name,
            worktree_path=worktree_path,
            container_id=ws_container.id,
            pause_container_id=pause.id,
            active_sidecars=[],
        )

    def get_sandbox_backend(self, handle: SandboxHandle) -> BaseSandbox:
        if not handle.container_id:
            raise RuntimeError("Workspace container_id missing")
        return DockerPodSandbox(
            client=self._get_client(),
            container_id=handle.container_id,
            workspace_id=handle.workspace_id,
        )

    def start_sidecar_profile(self, handle: SandboxHandle, profile: SidecarProfileSpec) -> list[dict[str, Any]]:
        """Launch E2E sidecars attached to the PR's isolated Pod network (`127.0.0.1`)."""
        if not handle.pause_container_id:
            raise RuntimeError("Cannot start sidecars without pause network holder")
        client = self._get_client()
        started: list[dict[str, Any]] = []
        for svc in profile.services:
            img = self._ensure_image(svc.image)
            name = f"deepreviewer-sc-{handle.workspace_id[:12]}-{svc.name}"
            try:
                old = client.containers.get(name)
                old.remove(force=True)
            except NotFound:
                pass
            container = client.containers.run(
                img,
                command=svc.command or None,
                name=name,
                detach=True,
                network_mode=f"container:{handle.pause_container_id}",
                environment=svc.env,
                labels={
                    "deepreviewer.workspace_id": handle.workspace_id,
                    "deepreviewer.role": "sidecar",
                    "deepreviewer.service": svc.name,
                },
            )
            started.append({"name": svc.name, "container_id": container.id, "image": img, "ports": svc.ports})
        handle.active_sidecars = started
        return started

    def run_chaos_action(self, handle: SandboxHandle, service_name: str, action: str) -> str:
        client = self._get_client()
        target = next((s for s in handle.active_sidecars if s["name"] == service_name), None)
        if not target:
            return f"Sidecar service `{service_name}` is not running."
        container = client.containers.get(target["container_id"])
        if action in {"pause", "pause_tc"}:
            container.pause()
            return f"Paused sidecar `{service_name}` ({container.short_id})"
        if action in {"unpause", "unpause_tc"}:
            container.unpause()
            return f"Unpaused sidecar `{service_name}` ({container.short_id})"
        if action in {"restart", "restart_tc"}:
            container.restart(timeout=5)
            return f"Restarted sidecar `{service_name}` ({container.short_id})"
        return f"Unsupported chaos action: {action}"

    def stop_sidecars(self, handle: SandboxHandle) -> None:
        client = self._get_client()
        for sc in list(handle.active_sidecars):
            with contextlib.suppress(NotFound):
                client.containers.get(sc["container_id"]).remove(force=True)
        handle.active_sidecars = []

    def suspend(self, handle: SandboxHandle) -> None:
        """Tear down heavy sidecars and stop workspace container (0 CPU/RAM while retaining worktree & caches)."""
        self.stop_sidecars(handle)
        client = self._get_client()
        if handle.container_id:
            with contextlib.suppress(NotFound):
                client.containers.get(handle.container_id).stop(timeout=5)

    def resume(self, handle: SandboxHandle) -> None:
        """Warm-wake a suspended workspace container (~300ms)."""
        client = self._get_client()
        if handle.pause_container_id:
            pause = client.containers.get(handle.pause_container_id)
            pause.reload()
            if pause.status != "running":
                pause.start()
        if handle.container_id:
            ws = client.containers.get(handle.container_id)
            ws.reload()
            if ws.status != "running":
                ws.start()

    def destroy(self, handle: SandboxHandle) -> None:
        """Permanently remove sidecars, workspace container, and pause network holder."""
        self.stop_sidecars(handle)
        client = self._get_client()
        for cid in (handle.container_id, handle.pause_container_id):
            if cid:
                with contextlib.suppress(NotFound):
                    client.containers.get(cid).remove(force=True)


class OpenSandboxRuntime(WorkspaceRuntime):
    """Cluster-ready adapter interface for Alibaba OpenSandbox (Apache-2.0, execd + K8s BatchSandbox)."""

    driver_name = "opensandbox"

    def __init__(self, *, server_url: str, api_key: str = "") -> None:
        self.server_url = server_url.rstrip("/")
        self.api_key = api_key

    def provision(
        self,
        *,
        workspace_id: str,
        worktree_path: Path,
        image: str,
        companion_mounts: dict[str, str] | None = None,
        extra_env: dict[str, str] | None = None,
        mem_limit: str | None = None,
        nano_cpus: int | None = None,
        pids_limit: int | None = None,
        network_mode: str | None = None,
    ) -> SandboxHandle:
        raise NotImplementedError(
            f"OpenSandbox cluster runtime configured for {self.server_url}; install `opensandbox` SDK and connect "
            "an active opensandbox-server/K8s controller, or set SANDBOX_DRIVER=docker_isolated_pod."
        )

    def get_sandbox_backend(self, handle: SandboxHandle) -> BaseSandbox:
        raise NotImplementedError("OpenSandbox backend requires active OpenSandbox runtime.")

    def start_sidecar_profile(self, handle: SandboxHandle, profile: SidecarProfileSpec) -> list[dict[str, Any]]:
        raise NotImplementedError("OpenSandbox sidecars run via K8s BatchSandbox pod spec.")

    def run_chaos_action(self, handle: SandboxHandle, service_name: str, action: str) -> str:
        raise NotImplementedError("OpenSandbox chaos hooks require cluster runtime.")

    def stop_sidecars(self, handle: SandboxHandle) -> None:
        return None

    def suspend(self, handle: SandboxHandle) -> None:
        return None

    def resume(self, handle: SandboxHandle) -> None:
        return None

    def destroy(self, handle: SandboxHandle) -> None:
        return None


class ReadonlyNoSandboxBackend(LocalWorktreeSandbox):
    """Tier-3 static-only read-only backend when Docker is unavailable or `readonly_no_sandbox` is selected.

    Allows safe read-only file inspection and read-only git/search commands, while strictly refusing
    all file mutations and arbitrary build/test/network execution.
    """

    _ALLOWED_READONLY_PREFIXES = (
        "ls",
        "cat",
        "head",
        "tail",
        "wc",
        "find",
        "grep",
        "rg",
        "pwd",
        "stat",
        "file",
        "git status",
        "git diff",
        "git log",
        "git show",
        "git branch",
        "git rev-parse",
        "git ls-files",
    )
    _FORBIDDEN_SHELL_TOKENS = (">", ">>", "$(", "`", "&&", "||", ";", "\n")

    @property
    def id(self) -> str:
        return f"readonly-no-sandbox:{self._workspace_id}"

    def execute(self, command: str, *, timeout: int | None = None) -> ExecuteResponse:
        stripped = command.strip()
        if not stripped:
            return ExecuteResponse(output="", exit_code=0, truncated=False)
        if any(tok in stripped for tok in self._FORBIDDEN_SHELL_TOKENS):
            return ExecuteResponse(
                output=(
                    "Read-only static mode (`readonly_no_sandbox`): shell chaining/redirection is disabled. "
                    "Use `read_file`, `grep`, or single read-only commands."
                ),
                exit_code=126,
                truncated=False,
            )
        segments = [seg.strip() for seg in stripped.split("|")]
        for seg in segments:
            if not any(seg == p or seg.startswith(p + " ") for p in self._ALLOWED_READONLY_PREFIXES):
                return ExecuteResponse(
                    output=(
                        f"Read-only static mode (`readonly_no_sandbox`): command `{seg.split()[0]}` is disabled "
                        "because container sandbox execution is not active. Continue review using static code inspection."
                    ),
                    exit_code=126,
                    truncated=False,
                )
        return super().execute(stripped, timeout=min(timeout or 30, 30))

    def upload_files(self, files: list[tuple[str, bytes]]) -> list[FileUploadResponse]:
        return [FileUploadResponse(path=path, error="permission_denied") for path, _ in files]


class ReadonlyNoSandboxRuntime(WorkspaceRuntime):
    """Tier-3 zero-Docker runtime backed by `ReadonlyNoSandboxBackend`."""

    driver_name = "readonly_no_sandbox"

    def provision(
        self,
        *,
        workspace_id: str,
        worktree_path: Path,
        image: str,
        companion_mounts: dict[str, str] | None = None,
        extra_env: dict[str, str] | None = None,
        mem_limit: str | None = None,
        nano_cpus: int | None = None,
        pids_limit: int | None = None,
        network_mode: str | None = None,
    ) -> SandboxHandle:
        return SandboxHandle(
            workspace_id=workspace_id,
            driver=self.driver_name,
            worktree_path=worktree_path,
            container_id=f"readonly-{workspace_id[:12]}",
        )

    def get_sandbox_backend(self, handle: SandboxHandle) -> BaseSandbox:
        return ReadonlyNoSandboxBackend(
            workspace_id=handle.workspace_id,
            worktree_path=handle.worktree_path,
        )

    def start_sidecar_profile(self, handle: SandboxHandle, profile: SidecarProfileSpec) -> list[dict[str, Any]]:
        return [{"name": s.name, "status": "disabled_in_readonly_no_sandbox"} for s in profile.services]

    def run_chaos_action(self, handle: SandboxHandle, service_name: str, action: str) -> str:
        return "Chaos actions are unavailable in readonly_no_sandbox static mode."

    def stop_sidecars(self, handle: SandboxHandle) -> None:
        handle.active_sidecars = []

    def suspend(self, handle: SandboxHandle) -> None:
        self.stop_sidecars(handle)

    def resume(self, handle: SandboxHandle) -> None:
        return None

    def destroy(self, handle: SandboxHandle) -> None:
        self.stop_sidecars(handle)


def is_docker_available(docker_host: str = "") -> bool:
    """Quickly probe whether a Docker daemon is reachable for Tier 1/2 sandbox containers."""
    try:
        if docker_host:
            client = docker.DockerClient(base_url=docker_host, timeout=3)
        else:
            orb_sock = Path.home() / ".orbstack/run/docker.sock"
            if not os.environ.get("DOCKER_HOST") and orb_sock.exists():
                client = docker.DockerClient(base_url=f"unix://{orb_sock}", timeout=3)
            else:
                client = docker.from_env(timeout=3)
        client.ping()
        client.close()
        return True
    except Exception:
        return False


class LocalWorktreeRuntime(WorkspaceRuntime):
    """Lightweight host-worktree runtime for fast tests/CI without requiring Docker images."""

    driver_name = "local_worktree"

    def provision(
        self,
        *,
        workspace_id: str,
        worktree_path: Path,
        image: str,
        companion_mounts: dict[str, str] | None = None,
        extra_env: dict[str, str] | None = None,
        mem_limit: str | None = None,
        nano_cpus: int | None = None,
        pids_limit: int | None = None,
        network_mode: str | None = None,
    ) -> SandboxHandle:
        return SandboxHandle(
            workspace_id=workspace_id,
            driver=self.driver_name,
            worktree_path=worktree_path,
            container_id=f"local-{workspace_id[:12]}",
        )

    def get_sandbox_backend(self, handle: SandboxHandle) -> BaseSandbox:
        return LocalWorktreeSandbox(
            workspace_id=handle.workspace_id,
            worktree_path=handle.worktree_path,
        )

    def start_sidecar_profile(self, handle: SandboxHandle, profile: SidecarProfileSpec) -> list[dict[str, Any]]:
        return [{"name": s.name, "status": "simulated_in_local_mode"} for s in profile.services]

    def run_chaos_action(self, handle: SandboxHandle, service_name: str, action: str) -> str:
        return f"Local mode simulated chaos `{action}` on `{service_name}`"

    def stop_sidecars(self, handle: SandboxHandle) -> None:
        handle.active_sidecars = []

    def suspend(self, handle: SandboxHandle) -> None:
        self.stop_sidecars(handle)

    def resume(self, handle: SandboxHandle) -> None:
        return None

    def destroy(self, handle: SandboxHandle) -> None:
        self.stop_sidecars(handle)


def build_workspace_runtime(
    driver: str,
    *,
    docker_host: str = "",
    oci_runtime: str = "",
    opensandbox_url: str = "",
    opensandbox_api_key: str = "",
) -> WorkspaceRuntime:
    if driver == "docker_isolated_pod":
        return DockerIsolatedPodRuntime(docker_host=docker_host, oci_runtime=oci_runtime)
    if driver == "opensandbox":
        return OpenSandboxRuntime(server_url=opensandbox_url, api_key=opensandbox_api_key)
    if driver == "readonly_no_sandbox":
        return ReadonlyNoSandboxRuntime()
    return LocalWorktreeRuntime()


async def arun_runtime_call(fn, *args, **kwargs):
    return await asyncio.to_thread(fn, *args, **kwargs)
