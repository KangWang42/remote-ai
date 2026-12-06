using System;
using System.Collections.Generic;
using System.IO;

namespace RemoteCli {
/// Guardrail preventing destructive Git checkpoint file restores on shared working directories.
/// Mirrors T3 Code's CheckpointRestoreSafety:
/// - Rejects file restore if any other active non-read-only thread or subagent shares the target path.
/// - Permits idle read-only side chats (mode == "read") that never modified workspace files.
/// - Rejects restore before touching disk if the provider cannot roll back conversation state when requested.
public static class CheckpointSafety {
    public sealed class ActiveWorkspaceUser {
        public string TerminalId = "";
        public string Folder = "";
        public string Mode = "";
        public bool Running;
        public bool ReadOnlySideChat;
        public bool HasPendingBackgroundWork;
    }

    public sealed class Verdict {
        public bool Allowed;
        public string Reason = "";
    }

    public static Verdict CheckRestoreIsolation(
        string requesterTerminalId,
        string targetFolder,
        bool requireIsolatedWorktree,
        bool isManagedWorktree,
        bool providerSupportsConversationRollback,
        bool alsoRewindConversation,
        IEnumerable<ActiveWorkspaceUser> activeUsers) {
        if (alsoRewindConversation && !providerSupportsConversationRollback) {
            return new Verdict {
                Allowed = false,
                Reason = "当前 AI 驱动不支持回滚对话上下文，为避免代码与对话状态错位，已拒绝文件回滚。"
            };
        }
        if (requireIsolatedWorktree && !isManagedWorktree) {
            return new Verdict {
                Allowed = false,
                Reason = "文件恢复要求独立 Worktree 工作区，请改用仅回退对话或先切至独立工作区。"
            };
        }
        string normTarget = NormalizePath(targetFolder);
        if (normTarget.Length == 0) {
            return new Verdict { Allowed = false, Reason = "目标工作区路径无效。" };
        }
        if (activeUsers != null) {
            foreach (var user in activeUsers) {
                if (user == null) continue;
                if (!String.IsNullOrEmpty(requesterTerminalId)
                    && String.Equals(user.TerminalId, requesterTerminalId, StringComparison.OrdinalIgnoreCase)) {
                    continue;
                }
                if (!user.Running && !user.HasPendingBackgroundWork) continue;
                // Read-only side chats without file writes never block a worktree restore.
                if (user.ReadOnlySideChat || String.Equals(user.Mode, "read", StringComparison.OrdinalIgnoreCase)) {
                    continue;
                }
                string otherPath = NormalizePath(user.Folder);
                if (otherPath.Length == 0) continue;
                if (PathsOverlap(normTarget, otherPath)) {
                    return new Verdict {
                        Allowed = false,
                        Reason = "当前目录正被另一段活跃对话或子任务共用，为防止覆盖他人改动，已拒绝恢复快照。"
                    };
                }
            }
        }
        return new Verdict { Allowed = true, Reason = "" };
    }

    static string NormalizePath(string path) {
        if (String.IsNullOrWhiteSpace(path)) return "";
        try { return Path.GetFullPath(path).TrimEnd('\\', '/').ToLowerInvariant(); }
        catch { return (path ?? "").Trim().TrimEnd('\\', '/').ToLowerInvariant(); }
    }

    static bool PathsOverlap(string a, string b) {
        if (a == b) return true;
        return a.StartsWith(b + "\\", StringComparison.Ordinal) || b.StartsWith(a + "\\", StringComparison.Ordinal);
    }
}
}
