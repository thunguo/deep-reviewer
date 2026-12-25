"use client";

import { useState } from "react";
import {
  CheckCircle2,
  ExternalLink,
  KeyRound,
  ShieldCheck,
  Trash2,
  X,
} from "lucide-react";
import type { UserProfile } from "@/lib/types";
import { QuietBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

interface GitHubPATDialogProps {
  open: boolean;
  onClose: () => void;
  user?: UserProfile;
  isBusy: boolean;
  onBindPAT: (token: string) => Promise<void>;
  onDeletePAT: () => Promise<void>;
}

const CLASSIC_PAT_URL =
  "https://github.com/settings/tokens/new?scopes=public_repo,workflow&description=Seata-Go-Review-Workbench";

export function GitHubPATDialog({
  open,
  onClose,
  user,
  isBusy,
  onBindPAT,
  onDeletePAT,
}: GitHubPATDialogProps) {
  const [tokenInput, setTokenInput] = useState("");
  const [localError, setLocalError] = useState<string | null>(null);

  if (!open) return null;

  const hasPat = Boolean(user?.has_personal_pat);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setLocalError(null);
    const trimmed = tokenInput.trim();
    if (!trimmed) {
      setLocalError("请输入你的 GitHub Classic PAT（ghp_ 开头）。");
      return;
    }
    if (trimmed.startsWith("github_pat_")) {
      setLocalError(
        "Apache 组织同样限制 Fine-grained PAT（github_pat_），请使用上方链接创建 Classic PAT（ghp_ 开头）。"
      );
      return;
    }
    try {
      await onBindPAT(trimmed);
      setTokenInput("");
      onClose();
    } catch (err) {
      setLocalError((err as Error).message);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4 backdrop-blur-xs"
      onClick={onClose}
    >
      <div
        className="surface-floating w-full max-w-[500px] rounded-2xl p-6"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <span className="flex h-9 w-9 items-center justify-center rounded-xl border border-[var(--ai-accent-border)] bg-[var(--ai-accent-soft)] text-[var(--ai-accent)]">
              <KeyRound className="h-4.5 w-4.5" />
            </span>
            <div>
              <h2 className="text-base font-semibold text-foreground">
                本人 GitHub Classic PAT 写权限配置
              </h2>
              <p className="text-xs text-muted-foreground">
                仅限当前账号{" "}
                <span className="font-mono-code text-foreground">
                  @{user?.github_login}
                </span>{" "}
                独立使用，AES-256-GCM 加密存库
              </p>
            </div>
          </div>

          <button
            type="button"
            onClick={onClose}
            className="inline-flex h-8 w-8 items-center justify-center rounded-lg text-muted-foreground hover:bg-accent hover:text-foreground cursor-pointer"
            aria-label="关闭"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="mt-4 space-y-3 rounded-xl border border-border bg-rail/60 p-4 text-[13px] leading-relaxed text-muted-foreground">
          <p>
            <strong className="text-foreground">为什么需要？</strong>
            <code className="mx-1 rounded bg-secondary px-1.5 py-0.5 font-mono-code text-xs text-foreground">
              apache
            </code>
            组织开启了 GitHub OAuth App 写权限限制。绑定你本人的{" "}
            <strong className="text-foreground">Classic PAT</strong> 后，即可在平台内直接完成：
          </p>
          <ul className="list-disc space-y-1 pl-5 text-xs">
            <li>一键批准首次贡献者 PR 的 GitHub Actions CI 工作流</li>
            <li>一键提交 Review 总结 + 精准代码行内评论到 GitHub PR</li>
            <li>具备仓库写权限的维护者直接执行 PR 合并</li>
          </ul>
          <a
            href={CLASSIC_PAT_URL}
            target="_blank"
            rel="noreferrer"
            className="inline-flex items-center gap-1.5 text-xs font-medium text-[var(--ai-accent)] hover:underline"
          >
            <span>前往 GitHub 一键生成 Classic PAT（已预选 public_repo + workflow）</span>
            <ExternalLink className="h-3.5 w-3.5" />
          </a>
        </div>

        {hasPat && (
          <div className="mt-4 flex items-center justify-between gap-3 rounded-xl border border-[var(--tone-emerald-border)] bg-[var(--tone-emerald-bg)] px-4 py-3">
            <div className="flex items-center gap-2 text-xs text-[var(--tone-emerald-fg)]">
              <CheckCircle2 className="h-4 w-4 shrink-0" />
              <div>
                <div className="font-semibold">已绑定本人 Classic PAT</div>
                {user?.personal_pat_scopes && (
                  <div className="font-mono-code opacity-85">
                    Scopes: {user.personal_pat_scopes}
                  </div>
                )}
              </div>
            </div>

            <Button
              type="button"
              variant="outline"
              size="xs"
              disabled={isBusy}
              onClick={async () => {
                await onDeletePAT();
              }}
            >
              <Trash2 className="h-3.5 w-3.5" />
              <span>解除绑定</span>
            </Button>
          </div>
        )}

        <form onSubmit={handleSubmit} className="mt-4 space-y-3">
          <div className="space-y-1.5">
            <label
              htmlFor="classic-pat-input"
              className="flex items-center justify-between text-xs font-medium text-foreground"
            >
              <span>{hasPat ? "更新 Classic PAT" : "粘贴 Classic PAT (ghp_...)"}</span>
              <QuietBadge tone="neutral">绝不注入沙箱</QuietBadge>
            </label>
            <Input
              id="classic-pat-input"
              type="password"
              autoComplete="off"
              value={tokenInput}
              onChange={(e) => setTokenInput(e.target.value)}
              placeholder="ghp_xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx"
              className="font-mono-code text-xs"
            />
          </div>

          {localError && (
            <div className="rounded-lg border border-[var(--tone-rose-border)] bg-[var(--tone-rose-bg)] px-3 py-2 text-xs text-[var(--tone-rose-fg)]">
              {localError}
            </div>
          )}

          <div className="flex items-center justify-end gap-2 pt-1">
            <Button type="button" variant="ghost" size="sm" onClick={onClose}>
              取消
            </Button>
            <Button type="submit" variant="default" size="sm" disabled={isBusy || !tokenInput.trim()}>
              <ShieldCheck className="h-3.5 w-3.5" />
              <span>{isBusy ? "校验并加密保存..." : "校验身份并绑定"}</span>
            </Button>
          </div>
        </form>
      </div>
    </div>
  );
}
