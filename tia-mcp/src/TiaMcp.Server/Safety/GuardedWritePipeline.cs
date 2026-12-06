using System;
using System.Collections.Generic;
using System.Linq;
using TiaMcp.Contracts;
using TiaMcp.Server.Openness;

namespace TiaMcp.Server.Safety
{
    /// <summary>
    /// 受保护写入管线（综合 Herzog + BetterTIA + Czarnak）：
    /// 目标路径防漂移 → F-Block 禁写 → 乐观锁内容哈希校验 → 写前快照持久化 →
    /// 写入/精准行编辑 → 编译验证 → 新增错误自动回滚。
    /// </summary>
    public sealed class GuardedWritePipeline
    {
        private readonly ITiaSession _session;
        private readonly SnapshotManager _snapshots;
        private readonly string? _configuredProjectPath;

        public GuardedWritePipeline(
            ITiaSession session,
            SnapshotManager snapshots,
            string? configuredProjectPath = null)
        {
            _session = session ?? throw new ArgumentNullException(nameof(session));
            _snapshots = snapshots ?? throw new ArgumentNullException(nameof(snapshots));
            _configuredProjectPath = configuredProjectPath;
        }

        public BlockWriteResult WriteBlock(BlockWriteRequest request)
        {
            var projectPath = string.IsNullOrWhiteSpace(request.ProjectPath)
                ? (_configuredProjectPath ?? string.Empty)
                : request.ProjectPath;

            var (projOk, projErr) = CommandValidator.ValidateProjectPath(projectPath, _configuredProjectPath);
            if (!projOk)
                return FailBlock(request.BlockName, "INVALID_PROJECT_PATH", projErr!);

            var (nameOk, nameErr) = CommandValidator.ValidateBlockName(request.BlockName);
            if (!nameOk)
                return FailBlock(request.BlockName, "INVALID_BLOCK_NAME", nameErr!);

            // 1. 静态 F-Block / 安全块禁写拦截
            if (FailSafeGuard.IsFailSafeBlock(request.BlockName, request.ProgrammingLanguage))
            {
                return FailBlock(
                    request.BlockName,
                    "FAILSAFE_BLOCK_READONLY",
                    $"禁止写入 Fail-Safe 安全块（永远只读）: {request.BlockName}"
                );
            }

            // 2. 读取现有块，核查真实 Fail-Safe 属性与乐观锁内容哈希
            var existing = _session.ReadBlockSource(projectPath, request.BlockName);
            if (existing.Exists && FailSafeGuard.IsFailSafeBlock(existing.BlockName, existing.ProgrammingLanguage, existing.IsFailSafe))
            {
                return FailBlock(
                    request.BlockName,
                    "FAILSAFE_BLOCK_READONLY",
                    $"目标块在工程中为 Fail-Safe 块（{existing.ProgrammingLanguage}），绝对禁止修改: {request.BlockName}"
                );
            }

            if (!string.IsNullOrWhiteSpace(request.ExpectedHash))
            {
                if (!existing.Exists)
                    return FailBlock(request.BlockName, "OPTIMISTIC_LOCK_FAILED", "指定了 expectedHash，但目标块不存在");
                var (hashOk, hashErr) = OptimisticLockGuard.Verify(request.ExpectedHash, existing.Source);
                if (!hashOk)
                    return FailBlock(request.BlockName, "OPTIMISTIC_LOCK_CONFLICT", hashErr!);
            }

            // 3. 计算写入内容（支持整块覆盖或精准行级 edits）
            string newContent;
            if (request.Edits != null && request.Edits.Count > 0)
            {
                if (!existing.Exists)
                    return FailBlock(request.BlockName, "BLOCK_NOT_FOUND", "精准行编辑要求目标块已存在");
                try
                {
                    newContent = CommandValidator.ApplyLineEdits(existing.Source, request.Edits);
                }
                catch (Exception ex)
                {
                    return FailBlock(request.BlockName, "LINE_EDIT_OUT_OF_RANGE", ex.Message);
                }
            }
            else if (!string.IsNullOrWhiteSpace(request.Content))
            {
                newContent = request.Content!;
            }
            else
            {
                return FailBlock(request.BlockName, "EMPTY_CONTENT", "必须提供 content 或 edits");
            }

            var format = string.IsNullOrWhiteSpace(request.Format) ? "scl" : request.Format.Trim().ToLowerInvariant();

            // 4. 捕获写入前编译基线错误数 + 持久化写前快照
            var baselineCompile = _session.Compile(projectPath);
            var snapshot = _snapshots.CreateSnapshot(
                operation: "tia_block_write",
                targetName: request.BlockName,
                format: existing.Exists ? existing.Format : format,
                existedBefore: existing.Exists,
                previousContent: existing.Exists ? existing.Source : string.Empty
            );

            // 5. 执行写入并立即编译验证
            try
            {
                _session.WriteBlock(projectPath, request.BlockName, format, newContent);
            }
            catch (Exception ex)
            {
                RollbackFromSnapshot(projectPath, snapshot, existing.Source);
                return new BlockWriteResult
                {
                    Ok = false,
                    BlockName = request.BlockName,
                    SnapshotId = snapshot.SnapshotId,
                    RolledBack = true,
                    Error = new ErrorModel { Code = "WRITE_FAILED_ROLLED_BACK", Message = ex.Message },
                };
            }

            var postCompile = _session.Compile(projectPath);
            if (!postCompile.Success && postCompile.ErrorCount > baselineCompile.ErrorCount)
            {
                // 编译新增错误 → 自动回滚至写前快照（Herzog 模式）
                RollbackFromSnapshot(projectPath, snapshot, existing.Source);
                return new BlockWriteResult
                {
                    Ok = false,
                    BlockName = request.BlockName,
                    SnapshotId = snapshot.SnapshotId,
                    RolledBack = true,
                    CompileReport = postCompile,
                    Error = new ErrorModel
                    {
                        Code = "COMPILE_ERROR_AUTO_ROLLED_BACK",
                        Message = $"编译新增 {postCompile.ErrorCount - baselineCompile.ErrorCount} 个错误，已自动回滚至写前快照 {snapshot.SnapshotId}",
                    },
                };
            }

            return new BlockWriteResult
            {
                Ok = true,
                BlockName = request.BlockName,
                SnapshotId = snapshot.SnapshotId,
                RolledBack = false,
                NewContentHash = OptimisticLockGuard.ComputeContentHash(newContent),
                CompileReport = postCompile,
            };
        }

        public TagWriteResult WriteTag(TagWriteRequest request)
        {
            var projectPath = string.IsNullOrWhiteSpace(request.ProjectPath)
                ? (_configuredProjectPath ?? string.Empty)
                : request.ProjectPath;

            var (projOk, projErr) = CommandValidator.ValidateProjectPath(projectPath, _configuredProjectPath);
            if (!projOk)
                return FailTag(request.Action, request.TagName, "INVALID_PROJECT_PATH", projErr!);

            if (FailSafeGuard.IsForbiddenTag(request.TagName))
            {
                return FailTag(
                    request.Action,
                    request.TagName,
                    "FORBIDDEN_SAFETY_TAG",
                    $"禁止修改急停/安全标签: {request.TagName}"
                );
            }

            var action = (request.Action ?? "upsert").Trim().ToLowerInvariant();
            var existingTags = _session.ReadTags(projectPath, request.TableName);

            if (action == "upsert" || action == "create" || action == "update")
            {
                var (addrOk, addrErr) = CommandValidator.ValidateLogicalAddress(request.LogicalAddress);
                if (!addrOk)
                    return FailTag(action, request.TagName, "INVALID_LOGICAL_ADDRESS", addrErr!);

                // 写前地址冲突检查
                var conflict = existingTags.FirstOrDefault(t =>
                    string.Equals(t.LogicalAddress, request.LogicalAddress, StringComparison.OrdinalIgnoreCase) &&
                    !string.Equals(t.Name, request.TagName, StringComparison.OrdinalIgnoreCase));
                if (conflict != null)
                {
                    return FailTag(
                        action,
                        request.TagName,
                        "ADDRESS_CONFLICT",
                        $"逻辑地址 {request.LogicalAddress} 已被标签 {conflict.Name} 占用"
                    );
                }

                var snap = _snapshots.CreateSnapshot(
                    "tia_tag_write",
                    request.TagName,
                    "json",
                    existingTags.Any(t => string.Equals(t.Name, request.TagName, StringComparison.OrdinalIgnoreCase)),
                    System.Text.Json.JsonSerializer.Serialize(existingTags)
                );

                _session.UpsertTag(projectPath, request);
                return new TagWriteResult
                {
                    Ok = true,
                    Action = action,
                    TagName = request.TagName,
                    SnapshotId = snap.SnapshotId,
                };
            }

            if (action == "delete")
            {
                var snap = _snapshots.CreateSnapshot(
                    "tia_tag_delete",
                    request.TagName,
                    "json",
                    existingTags.Any(t => string.Equals(t.Name, request.TagName, StringComparison.OrdinalIgnoreCase)),
                    System.Text.Json.JsonSerializer.Serialize(existingTags)
                );
                _session.DeleteTag(projectPath, request.TableName, request.TagName);
                return new TagWriteResult
                {
                    Ok = true,
                    Action = "delete",
                    TagName = request.TagName,
                    SnapshotId = snap.SnapshotId,
                };
            }

            return FailTag(action, request.TagName, "INVALID_ACTION", $"不支持的标签操作: {request.Action}");
        }

        public Ob1WireResult WireFbToOb1(Ob1WireRequest request)
        {
            var projectPath = string.IsNullOrWhiteSpace(request.ProjectPath)
                ? (_configuredProjectPath ?? string.Empty)
                : request.ProjectPath;

            var (projOk, projErr) = CommandValidator.ValidateProjectPath(projectPath, _configuredProjectPath);
            if (!projOk)
            {
                return new Ob1WireResult
                {
                    Ok = false,
                    Error = new ErrorModel { Code = "INVALID_PROJECT_PATH", Message = projErr! },
                };
            }

            string scl;
            try
            {
                scl = Ob1SclGenerator.GenerateCombinedScl(request.FbNames);
            }
            catch (Exception ex)
            {
                return new Ob1WireResult
                {
                    Ok = false,
                    Error = new ErrorModel { Code = "INVALID_FB_LIST", Message = ex.Message },
                };
            }

            var writeRes = WriteBlock(new BlockWriteRequest
            {
                ProjectPath = projectPath,
                BlockName = "Main",
                Format = "scl",
                Content = scl,
            });

            return new Ob1WireResult
            {
                Ok = writeRes.Ok,
                WiredFbs = new List<string>(request.FbNames),
                GeneratedScl = scl,
                SnapshotId = writeRes.SnapshotId,
                RolledBack = writeRes.RolledBack,
                CompileReport = writeRes.CompileReport,
                Error = writeRes.Error,
            };
        }

        public UndoResult Undo(string projectPath, string? snapshotId = null)
        {
            var resolvedPath = string.IsNullOrWhiteSpace(projectPath)
                ? (_configuredProjectPath ?? string.Empty)
                : projectPath;

            var (projOk, projErr) = CommandValidator.ValidateProjectPath(resolvedPath, _configuredProjectPath);
            if (!projOk)
            {
                return new UndoResult
                {
                    Ok = false,
                    Error = new ErrorModel { Code = "INVALID_PROJECT_PATH", Message = projErr! },
                };
            }

            var (record, content) = _snapshots.ResolveForUndo(snapshotId);
            if (record == null)
            {
                return new UndoResult
                {
                    Ok = false,
                    Error = new ErrorModel { Code = "NO_SNAPSHOT_AVAILABLE", Message = "没有可回滚的写前快照" },
                };
            }

            if (record.ExistedBefore)
                _session.WriteBlock(resolvedPath, record.TargetName, record.Format, content ?? string.Empty);
            else
                _session.DeleteBlock(resolvedPath, record.TargetName);

            _snapshots.MarkUndone(record.SnapshotId);
            return new UndoResult
            {
                Ok = true,
                SnapshotId = record.SnapshotId,
                TargetName = record.TargetName,
                Restored = true,
            };
        }

        private void RollbackFromSnapshot(string projectPath, SnapshotRecord snapshot, string previousContent)
        {
            if (snapshot.ExistedBefore)
                _session.WriteBlock(projectPath, snapshot.TargetName, snapshot.Format, previousContent);
            else
                _session.DeleteBlock(projectPath, snapshot.TargetName);
            _snapshots.MarkUndone(snapshot.SnapshotId);
        }

        private static BlockWriteResult FailBlock(string blockName, string code, string msg) =>
            new BlockWriteResult
            {
                Ok = false,
                BlockName = blockName ?? string.Empty,
                Error = new ErrorModel { Code = code, Message = msg },
            };

        private static TagWriteResult FailTag(string action, string tagName, string code, string msg) =>
            new TagWriteResult
            {
                Ok = false,
                Action = action ?? string.Empty,
                TagName = tagName ?? string.Empty,
                Error = new ErrorModel { Code = code, Message = msg },
            };
    }
}
