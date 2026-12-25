---
name: seata-remoting-protocol-v1
description: Audit Apache Seata-Go Getty/gRPC remoting, session reconnect RM re-registration, load balancing, and byte-level Seata Protocol v1 compatibility with Java Seata Server (TC).
license: Apache-2.0
metadata:
  path_triggers:
    - "pkg/remoting/**"
    - "pkg/protocol/**"
    - "pkg/compressor/**"
    - "pkg/util/bytes/**"
    - "pkg/util/errors/**"
    - "pkg/discovery/**"
---

# Seata-Go Remoting & Java TC Wire Protocol v1 Audit Skill

## Critical Invariants to Verify
1. **Byte-Level Java Seata v1 Wire Compatibility (`pkg/protocol/codec/`, `pkg/remoting/getty/readwriter.go`)**:
   - 16-byte header: Magic `0xda, 0xda`, Version `0x01`, `TotalLength (uint32 BE)`, `HeadLength (uint16 BE)`, `RequestType`, `CodecType`, `Compressor`, `RequestID (uint32 BE)`.
   - **Fragile `iota + N` Wire Codes**: `MessageType` (`pkg/protocol/message/constant.go`) and `TransactionErrorCode` (`pkg/util/errors/code.go`) map directly to Java Seata ordinals. Never insert/reorder constants in the middle!
   - Watch decimal-vs-hex `CodecType` values (`16=0x10`, `32=0x20`, `64=0x40`, `128=0x80`).
   - **Bounds & OOM Safety (#1214, #1215)**: Check `WriteString16Length` for silent `uint16` truncation (`len > 65535`), `ReadString32Length` for unbounded allocation from untrusted wire bytes, truncated buffer reads (`ReadUint32`/`ReadUint64`), and LZ4 decompression buffer sizing.
2. **TC Reconnect & RM Resource Re-Registration (#1195, #1216)**:
   - When a Getty TCP session or gRPC stream reconnects, TC loses its `resourceId -> Channel` map. Verify `SessionOpenHook` replays `RegisterRMRequest` directly on the **reconnected session/channel** (never via random load balance to another node!).
3. **MessageFuture Ownership & Receive-Loop Non-Blocking (#1163)**:
   - Each `MessageFuture` must have a single owner; duplicate or late responses must never block Getty's receive loop on an unbuffered channel, and `defer RemoveMessageFuture(id)` must always execute on timeout.
   - Multi-TC clusters: inbound `BranchCommit`/`BranchRollback` responses (`SendAsyncResponse`) should route back to the originating TC session, not randomly selected nodes.
   - Check nil-dereference hazards when `err == nil && resp == nil` (`rm_remoting.go`).
4. **IPv6 XID Parsing (#1228)**:
   - XIDs carry `<tc-ip>:<port>:<txId>`. Never parse host/port with naive `strings.Split(xid, ":")` — IPv6 addresses like `[::1]:8091:...` break naive splitting; use `strings.LastIndex` / `net.SplitHostPort`.
5. **Startup & Map Concurrency Races**:
   - Check `client.go` boot order (`RunEventLoop` vs `client.RegisterProcessor()`), `CodecManager.codecMap`, `gettyClientHandler.processorMap`, and double-checked `if instance == nil { once.Do(...) }` races under `go test -race`.
