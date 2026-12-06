using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using TiaMcp.Contracts;
using TiaMcp.Server.Openness;

namespace TiaMcp.Server.Safety
{
    /// <summary>
    /// 受保护写入管线（综合 Herzog + BetterTIA + Czarnak）：
    /// 目标路径防漂移 → F-Block 禁写 → 乐观锁内容哈希校验 → 先审计(intent)与写前快照持久化 →
    /// 写入/精准行编辑 → 编译验证 → 新增错误自动回滚 → 追加审计(outcome)。
    /// </summary>
    public sealed class GuardedWritePipeline
    {
        private static readonly JsonSerializerOptions TagSnapshotJsonOpts = new JsonSerializerOptions
        {
            PropertyNameCaseInsensitive = true,
        };

        private readonly ITiaSession _session;
        private readonly SnapshotManager _snapshots;
        private readonly CliOptions _options;

        public GuardedWritePipeline(
            ITiaSession session,
            SnapshotManager snapshots,
            CliOptions options)
        {
            _session = session ?? throw new ArgumentNullException(nameof(session));
            _snapshots = snapshots ?? throw new ArgumentNullException(nameof(snapshots));
            _options = options ?? throw new ArgumentNullException(nameof(options));
        }

        public GuardedWritePipeline(
            ITiaSession session,
            SnapshotManager snapshots,
            string? configuredProjectPath = null,
            bool allowDefaultProjectFallback = false)
            : this(
                session,
                snapshots,
                new CliOptions
                {
                    ProjectPath = configuredProjectPath,
                    FakeSession = allowDefaultProjectFallback,
                })
        {
        }

        public BlockWriteResult WriteBlock(BlockWriteRequest request)
        {
            var projectPath = _options.ResolveProjectPath(request.ProjectPath);
            AuditIntent("tia_block_write", request.BlockName, projectPath);

            var (projOk, projErr) = CommandValidator.ValidateProjectPath(projectPath, _options.ProjectPath);
            if (!projOk)
                return FinishBlock(projectPath, FailBlock(request.BlockName, "INVALID_PROJECT_PATH", projErr!));

            var (nameOk, nameErr) = CommandValidator.ValidateBlockName(request.BlockName);
            if (!nameOk)
                return FinishBlock(projectPath, FailBlock(request.BlockName, "INVALID_BLOCK_NAME", nameErr!));

            // 1. 静态 F-Block / 安全块禁写拦截
            if (FailSafeGuard.IsFailSafeBlock(request.BlockName, request.ProgrammingLanguage))
            {
                return FinishBlock(
                    projectPath,
                    FailBlock(
                        request.BlockName,
                        "FAILSAFE_BLOCK_READONLY",
                        $"禁止写入 Fail-Safe 安全块（永远只读）: {request.BlockName}"
                    )
                );
            }

            // 2. 读取现有块，核查真实 Fail-Safe 属性与乐观锁内容哈希
            var existing = _session.ReadBlockSource(projectPath, request.BlockName);
            if (existing.Exists && FailSafeGuard.IsFailSafeBlock(existing.BlockName, existing.ProgrammingLanguage, existing.IsFailSafe))
            {
                return FinishBlock(
                    projectPath,
                    FailBlock(
                        request.BlockName,
                        "FAILSAFE_BLOCK_READONLY",
                        $"目标块在工程中为 Fail-Safe 块（{existing.ProgrammingLanguage}），绝对禁止修改: {request.BlockName}"
                    )
                );
            }

            if (!string.IsNullOrWhiteSpace(request.ExpectedHash))
            {
                if (!existing.Exists)
                    return FinishBlock(projectPath, FailBlock(request.BlockName, "OPTIMISTIC_LOCK_FAILED", "指定了 expectedHash，但目标块不存在"));
                var (hashOk, hashErr) = OptimisticLockGuard.Verify(request.ExpectedHash, existing.Source);
                if (!hashOk)
                    return FinishBlock(projectPath, FailBlock(request.BlockName, "OPTIMISTIC_LOCK_CONFLICT", hashErr!));
            }

            // 3. 校验格式并计算写入内容（支持整块覆盖或精准行级 edits）
            var format = string.IsNullOrWhiteSpace(request.Format) ? "scl" : request.Format.Trim().ToLowerInvariant();
            if (format != "scl" && format != "xml")
                return FinishBlock(projectPath, FailBlock(request.BlockName, "INVALID_FORMAT", $"不支持的块格式: {request.Format}（仅允许 scl 或 xml）"));

            string newContent;
            if (request.Edits != null && request.Edits.Count > 0)
            {
                if (!existing.Exists)
                    return FinishBlock(projectPath, FailBlock(request.BlockName, "BLOCK_NOT_FOUND", "精准行编辑要求目标块已存在"));

                var existingFormat = string.IsNullOrWhiteSpace(existing.Format)
                    ? "scl"
                    : existing.Format.Trim().ToLowerInvariant();
                if (!string.Equals(existingFormat, format, StringComparison.OrdinalIgnoreCase))
                {
                    return FinishBlock(
                        projectPath,
                        FailBlock(
                            request.BlockName,
                            "FORMAT_MISMATCH",
                            $"行级编辑格式不匹配：目标块 {request.BlockName} 实际格式为 {existingFormat}，请求格式为 {format}，禁止执行行编辑"
                        )
                    );
                }

                try
                {
                    newContent = CommandValidator.ApplyLineEdits(existing.Source, request.Edits);
                }
                catch (Exception ex)
                {
                    return FinishBlock(projectPath, FailBlock(request.BlockName, "LINE_EDIT_OUT_OF_RANGE", ex.Message));
                }
            }
            else if (!string.IsNullOrWhiteSpace(request.Content))
            {
                newContent = request.Content!;
            }
            else
            {
                return FinishBlock(projectPath, FailBlock(request.BlockName, "EMPTY_CONTENT", "必须提供 content 或 edits"));
            }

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
                return FinishBlock(
                    projectPath,
                    new BlockWriteResult
                    {
                        Ok = false,
                        BlockName = request.BlockName,
                        SnapshotId = snapshot.SnapshotId,
                        RolledBack = true,
                        Error = new ErrorModel { Code = "WRITE_FAILED_ROLLED_BACK", Message = ex.Message },
                    }
                );
            }

            var postCompile = _session.Compile(projectPath);
            if (!postCompile.Success && postCompile.ErrorCount > baselineCompile.ErrorCount)
            {
                // 编译新增错误 → 自动回滚至写前快照（Herzog 模式）
                RollbackFromSnapshot(projectPath, snapshot, existing.Source);
                return FinishBlock(
                    projectPath,
                    new BlockWriteResult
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
                    }
                );
            }

            return FinishBlock(
                projectPath,
                new BlockWriteResult
                {
                    Ok = true,
                    BlockName = request.BlockName,
                    SnapshotId = snapshot.SnapshotId,
                    RolledBack = false,
                    NewContentHash = OptimisticLockGuard.ComputeContentHash(newContent),
                    CompileReport = postCompile,
                }
            );
        }

        public TagWriteResult WriteTag(TagWriteRequest request)
        {
            var projectPath = _options.ResolveProjectPath(request.ProjectPath);
            var action = (request.Action ?? "upsert").Trim().ToLowerInvariant();
            AuditIntent("tia_tag_write", $"{action}:{request.TagName}", projectPath);

            var (projOk, projErr) = CommandValidator.ValidateProjectPath(projectPath, _options.ProjectPath);
            if (!projOk)
                return FinishTag(projectPath, FailTag(action, request.TagName, "INVALID_PROJECT_PATH", projErr!));

            if (FailSafeGuard.IsForbiddenTag(request.TagName))
            {
                return FinishTag(
                    projectPath,
                    FailTag(
                        action,
                        request.TagName,
                        "FORBIDDEN_SAFETY_TAG",
                        $"禁止修改急停/安全标签: {request.TagName}"
                    )
                );
            }

            var existingTags = _session.ReadTags(projectPath, request.TableName);

            if (action == "upsert" || action == "create" || action == "update")
            {
                var (addrOk, addrErr) = CommandValidator.ValidateLogicalAddress(request.LogicalAddress);
                if (!addrOk)
                    return FinishTag(projectPath, FailTag(action, request.TagName, "INVALID_LOGICAL_ADDRESS", addrErr!));

                // 写前地址冲突检查
                var conflict = existingTags.FirstOrDefault(t =>
                    string.Equals(t.LogicalAddress, request.LogicalAddress, StringComparison.OrdinalIgnoreCase) &&
                    !string.Equals(t.Name, request.TagName, StringComparison.OrdinalIgnoreCase));
                if (conflict != null)
                {
                    return FinishTag(
                        projectPath,
                        FailTag(
                            action,
                            request.TagName,
                            "ADDRESS_CONFLICT",
                            $"逻辑地址 {request.LogicalAddress} 已被标签 {conflict.Name} 占用"
                        )
                    );
                }

                var snap = _snapshots.CreateSnapshot(
                    "tia_tag_write",
                    request.TagName,
                    "json",
                    existingTags.Any(t => string.Equals(t.Name, request.TagName, StringComparison.OrdinalIgnoreCase)),
                    JsonSerializer.Serialize(existingTags)
                );

                try
                {
                    _session.UpsertTag(projectPath, request);
                }
                catch (Exception ex)
                {
                    return FinishTag(
                        projectPath,
                        FailTag(action, request.TagName, "TAG_WRITE_FAILED", ex.Message),
                        snap.SnapshotId
                    );
                }

                return FinishTag(
                    projectPath,
                    new TagWriteResult
                    {
                        Ok = true,
                        Action = action,
                        TagName = request.TagName,
                        SnapshotId = snap.SnapshotId,
                    }
                );
            }

            if (action == "delete")
            {
                var snap = _snapshots.CreateSnapshot(
                    "tia_tag_delete",
                    request.TagName,
                    "json",
                    existingTags.Any(t => string.Equals(t.Name, request.TagName, StringComparison.OrdinalIgnoreCase)),
                    JsonSerializer.Serialize(existingTags)
                );
                try
                {
                    _session.DeleteTag(projectPath, request.TableName, request.TagName);
                }
                catch (Exception ex)
                {
                    return FinishTag(
                        projectPath,
                        FailTag(action, request.TagName, "TAG_DELETE_FAILED", ex.Message),
                        snap.SnapshotId
                    );
                }

                return FinishTag(
                    projectPath,
                    new TagWriteResult
                    {
                        Ok = true,
                        Action = "delete",
                        TagName = request.TagName,
                        SnapshotId = snap.SnapshotId,
                    }
                );
            }

            return FinishTag(projectPath, FailTag(action, request.TagName, "INVALID_ACTION", $"不支持的标签操作: {request.Action}"));
        }

        public Ob1WireResult WireFbToOb1(Ob1WireRequest request)
        {
            var projectPath = _options.ResolveProjectPath(request.ProjectPath);
            var targetSummary = request.FbNames != null && request.FbNames.Count > 0
                ? string.Join(",", request.FbNames)
                : "(empty)";
            AuditIntent("tia_ob1_wire_fb", targetSummary, projectPath);

            var (projOk, projErr) = CommandValidator.ValidateProjectPath(projectPath, _options.ProjectPath);
            if (!projOk)
            {
                return FinishOb1(
                    projectPath,
                    targetSummary,
                    new Ob1WireResult
                    {
                        Ok = false,
                        Error = new ErrorModel { Code = "INVALID_PROJECT_PATH", Message = projErr! },
                    }
                );
            }

            string scl;
            try
            {
                scl = Ob1SclGenerator.GenerateCombinedScl(request.FbNames!);
            }
            catch (Exception ex)
            {
                return FinishOb1(
                    projectPath,
                    targetSummary,
                    new Ob1WireResult
                    {
                        Ok = false,
                        Error = new ErrorModel { Code = "INVALID_FB_LIST", Message = ex.Message },
                    }
                );
            }

            var writeRes = WriteBlock(new BlockWriteRequest
            {
                ProjectPath = projectPath,
                BlockName = "Main",
                Format = "scl",
                Content = scl,
            });

            return FinishOb1(
                projectPath,
                targetSummary,
                new Ob1WireResult
                {
                    Ok = writeRes.Ok,
                    WiredFbs = new List<string>(request.FbNames!),
                    GeneratedScl = scl,
                    SnapshotId = writeRes.SnapshotId,
                    RolledBack = writeRes.RolledBack,
                    CompileReport = writeRes.CompileReport,
                    Error = writeRes.Error,
                }
            );
        }

        public UndoResult Undo(string projectPath, string? snapshotId = null)
        {
            var resolvedPath = _options.ResolveProjectPath(projectPath);
            AuditIntent("tia_undo", snapshotId ?? "(latest)", resolvedPath);

            var (projOk, projErr) = CommandValidator.ValidateProjectPath(resolvedPath, _options.ProjectPath);
            if (!projOk)
            {
                return FinishUndo(
                    resolvedPath,
                    new UndoResult
                    {
                        Ok = false,
                        SnapshotId = snapshotId,
                        Error = new ErrorModel { Code = "INVALID_PROJECT_PATH", Message = projErr! },
                    }
                );
            }

            var (record, content) = _snapshots.ResolveForUndo(snapshotId);
            if (record == null)
            {
                return FinishUndo(
                    resolvedPath,
                    new UndoResult
                    {
                        Ok = false,
                        SnapshotId = snapshotId,
                        Error = new ErrorModel { Code = "NO_SNAPSHOT_AVAILABLE", Message = "没有可回滚的写前快照" },
                    }
                );
            }

            var operation = (record.Operation ?? string.Empty).Trim().ToLowerInvariant();
            if (operation == "tia_tag_write" || operation == "tia_tag_delete")
            {
                return FinishUndo(resolvedPath, UndoTagSnapshot(resolvedPath, record, content));
            }

            if (operation == "tia_block_write" || string.IsNullOrEmpty(operation))
            {
                try
                {
                    if (record.ExistedBefore)
                        _session.WriteBlock(resolvedPath, record.TargetName, record.Format, content ?? string.Empty);
                    else
                        _session.DeleteBlock(resolvedPath, record.TargetName);
                }
                catch (Exception ex)
                {
                    return FinishUndo(
                        resolvedPath,
                        new UndoResult
                        {
                            Ok = false,
                            SnapshotId = record.SnapshotId,
                            TargetName = record.TargetName,
                            Restored = false,
                            Error = new ErrorModel { Code = "UNDO_BLOCK_FAILED", Message = ex.Message },
                        }
                    );
                }

                _snapshots.MarkUndone(record.SnapshotId);
                return FinishUndo(
                    resolvedPath,
                    new UndoResult
                    {
                        Ok = true,
                        SnapshotId = record.SnapshotId,
                        TargetName = record.TargetName,
                        Restored = true,
                    }
                );
            }

            return FinishUndo(
                resolvedPath,
                new UndoResult
                {
                    Ok = false,
                    SnapshotId = record.SnapshotId,
                    TargetName = record.TargetName,
                    Error = new ErrorModel
                    {
                        Code = "UNSUPPORTED_UNDO_OPERATION",
                        Message = $"不支持回滚的操作类型: {record.Operation}",
                    },
                }
            );
        }

        private UndoResult UndoTagSnapshot(string projectPath, SnapshotRecord record, string? content)
        {
            List<TagInfo>? previousTags;
            try
            {
                var raw = string.IsNullOrWhiteSpace(content) ? "[]" : content!;
                previousTags = JsonSerializer.Deserialize<List<TagInfo>>(raw, TagSnapshotJsonOpts);
            }
            catch (JsonException ex)
            {
                return new UndoResult
                {
                    Ok = false,
                    SnapshotId = record.SnapshotId,
                    TargetName = record.TargetName,
                    Error = new ErrorModel
                    {
                        Code = "CORRUPT_TAG_SNAPSHOT",
                        Message = $"标签快照反序列化失败: {ex.Message}",
                    },
                };
            }

            previousTags ??= new List<TagInfo>();
            var previousTag = previousTags.FirstOrDefault(
                t => string.Equals(t.Name, record.TargetName, StringComparison.OrdinalIgnoreCase)
            );

            if (record.ExistedBefore)
            {
                if (previousTag == null)
                {
                    return new UndoResult
                    {
                        Ok = false,
                        SnapshotId = record.SnapshotId,
                        TargetName = record.TargetName,
                        Error = new ErrorModel
                        {
                            Code = "TAG_NOT_IN_SNAPSHOT",
                            Message = $"标签快照缺少原标签定义: {record.TargetName}",
                        },
                    };
                }

                var targetTable = string.IsNullOrWhiteSpace(previousTag.TableName)
                    ? "Default tag table"
                    : previousTag.TableName;

                if (!string.IsNullOrWhiteSpace(previousTag.LogicalAddress))
                {
                    var currentTags = _session.ReadTags(projectPath, targetTable);
                    var addrConflict = currentTags.FirstOrDefault(t =>
                        string.Equals(t.LogicalAddress, previousTag.LogicalAddress, StringComparison.OrdinalIgnoreCase) &&
                        !string.Equals(t.Name, previousTag.Name, StringComparison.OrdinalIgnoreCase));
                    if (addrConflict != null)
                    {
                        return new UndoResult
                        {
                            Ok = false,
                            SnapshotId = record.SnapshotId,
                            TargetName = record.TargetName,
                            Restored = false,
                            Error = new ErrorModel
                            {
                                Code = "UNDO_ADDRESS_CONFLICT",
                                Message = $"无法恢复标签 {previousTag.Name}：原逻辑地址 {previousTag.LogicalAddress} 已被当前标签 {addrConflict.Name} 占用",
                            },
                        };
                    }
                }

                _session.UpsertTag(projectPath, new TagWriteRequest
                {
                    ProjectPath = projectPath,
                    Action = "upsert",
                    TableName = targetTable,
                    TagName = previousTag.Name,
                    DataType = previousTag.DataType,
                    LogicalAddress = previousTag.LogicalAddress,
                    Comment = previousTag.Comment,
                });
            }
            else
            {
                var tableName = previousTags.FirstOrDefault(t => !string.IsNullOrWhiteSpace(t.TableName))?.TableName
                    ?? _session.ReadTags(projectPath)
                        .FirstOrDefault(t => string.Equals(t.Name, record.TargetName, StringComparison.OrdinalIgnoreCase))?.TableName
                    ?? "Default tag table";

                _session.DeleteTag(projectPath, tableName, record.TargetName);
            }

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

        private void AuditIntent(string operation, string target, string projectPath)
        {
            _snapshots.AppendAuditRecord(new TiaAuditRecord
            {
                TimestampUtc = DateTime.UtcNow.ToString("O"),
                Phase = "intent",
                Operation = operation,
                Target = target ?? string.Empty,
                ProjectPath = projectPath ?? string.Empty,
            });
        }

        private BlockWriteResult FinishBlock(string projectPath, BlockWriteResult result)
        {
            _snapshots.AppendAuditRecord(new TiaAuditRecord
            {
                TimestampUtc = DateTime.UtcNow.ToString("O"),
                Phase = "outcome",
                Operation = "tia_block_write",
                Target = result.BlockName,
                ProjectPath = projectPath,
                Ok = result.Ok,
                SnapshotId = result.SnapshotId,
                RolledBack = result.RolledBack,
                ErrorCode = result.Error?.Code,
                ErrorMessage = result.Error?.Message,
            });
            return result;
        }

        private TagWriteResult FinishTag(string projectPath, TagWriteResult result, string? fallbackSnapshotId = null)
        {
            _snapshots.AppendAuditRecord(new TiaAuditRecord
            {
                TimestampUtc = DateTime.UtcNow.ToString("O"),
                Phase = "outcome",
                Operation = "tia_tag_write",
                Target = $"{result.Action}:{result.TagName}",
                ProjectPath = projectPath,
                Ok = result.Ok,
                SnapshotId = result.SnapshotId ?? fallbackSnapshotId,
                RolledBack = false,
                ErrorCode = result.Error?.Code,
                ErrorMessage = result.Error?.Message,
            });
            return result;
        }

        private Ob1WireResult FinishOb1(string projectPath, string targetSummary, Ob1WireResult result)
        {
            _snapshots.AppendAuditRecord(new TiaAuditRecord
            {
                TimestampUtc = DateTime.UtcNow.ToString("O"),
                Phase = "outcome",
                Operation = "tia_ob1_wire_fb",
                Target = targetSummary,
                ProjectPath = projectPath,
                Ok = result.Ok,
                SnapshotId = result.SnapshotId,
                RolledBack = result.RolledBack,
                ErrorCode = result.Error?.Code,
                ErrorMessage = result.Error?.Message,
            });
            return result;
        }

        private UndoResult FinishUndo(string projectPath, UndoResult result)
        {
            _snapshots.AppendAuditRecord(new TiaAuditRecord
            {
                TimestampUtc = DateTime.UtcNow.ToString("O"),
                Phase = "outcome",
                Operation = "tia_undo",
                Target = result.TargetName ?? result.SnapshotId ?? "(latest)",
                ProjectPath = projectPath,
                Ok = result.Ok,
                SnapshotId = result.SnapshotId,
                RolledBack = result.Restored,
                ErrorCode = result.Error?.Code,
                ErrorMessage = result.Error?.Message,
            });
            return result;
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
