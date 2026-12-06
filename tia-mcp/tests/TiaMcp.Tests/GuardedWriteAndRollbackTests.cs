using System;
using System.Collections.Generic;
using System.IO;
using TiaMcp.Contracts;
using TiaMcp.Server.Openness;
using TiaMcp.Server.Safety;
using Xunit;

namespace TiaMcp.Tests
{
    public sealed class GuardedWriteAndRollbackTests
    {
        private static string NewSnapshotDir() =>
            Path.Combine(Path.GetTempPath(), $"tiamcp_snap_{Guid.NewGuid():N}");

        [Theory]
        [InlineData("F_SafetyMain", "SCL")]
        [InlineData("Safety_Interlock", "SCL")]
        [InlineData("FB_ESTOP_Logic", "SCL")]
        [InlineData("NormalName", "F_LAD")]
        public void WriteBlock_RejectsFailSafeBlocksUnconditionally(string blockName, string lang)
        {
            var session = new FakeTiaSession();
            var snapshots = new SnapshotManager(NewSnapshotDir());
            var pipeline = new GuardedWritePipeline(session, snapshots, "demo_V21.ap21");

            var result = pipeline.WriteBlock(new BlockWriteRequest
            {
                ProjectPath = "demo_V21.ap21",
                BlockName = blockName,
                Format = "scl",
                Content = "FUNCTION_BLOCK \"X\" BEGIN END_FUNCTION_BLOCK",
                ProgrammingLanguage = lang,
            });

            Assert.False(result.Ok);
            Assert.Equal("FAILSAFE_BLOCK_READONLY", result.Error?.Code);
            Assert.Empty(session.Blocks);
        }

        [Fact]
        public void WriteBlock_RejectsExistingFailSafeBlockEvenIfCallerOmitsFlag()
        {
            var session = new FakeTiaSession();
            session.Blocks["MainLogic"] = new BlockSourceRecord
            {
                Exists = true,
                BlockName = "MainLogic",
                Format = "scl",
                Source = "// F-block",
                ProgrammingLanguage = "F_FBD",
                IsFailSafe = true,
            };
            var pipeline = new GuardedWritePipeline(session, new SnapshotManager(NewSnapshotDir()), "demo_V21.ap21");

            var result = pipeline.WriteBlock(new BlockWriteRequest
            {
                ProjectPath = "demo_V21.ap21",
                BlockName = "MainLogic",
                Content = "// overwritten",
            });

            Assert.False(result.Ok);
            Assert.Equal("FAILSAFE_BLOCK_READONLY", result.Error?.Code);
            Assert.Equal("// F-block", session.Blocks["MainLogic"].Source);
        }

        [Fact]
        public void WriteBlock_OptimisticLockPreventsConcurrentOverwrite()
        {
            var session = new FakeTiaSession();
            session.WriteBlock("demo_V21.ap21", "MotorFB", "scl", "line1\nline2\nline3");
            var pipeline = new GuardedWritePipeline(session, new SnapshotManager(NewSnapshotDir()), "demo_V21.ap21");

            var stale = pipeline.WriteBlock(new BlockWriteRequest
            {
                ProjectPath = "demo_V21.ap21",
                BlockName = "MotorFB",
                Content = "line1\nchanged\nline3",
                ExpectedHash = "0000000000000000",
            });
            Assert.False(stale.Ok);
            Assert.Equal("OPTIMISTIC_LOCK_CONFLICT", stale.Error?.Code);

            var currentHash = OptimisticLockGuard.ComputeContentHash("line1\nline2\nline3");
            var ok = pipeline.WriteBlock(new BlockWriteRequest
            {
                ProjectPath = "demo_V21.ap21",
                BlockName = "MotorFB",
                ExpectedHash = currentHash,
                Edits = new List<BlockLineEdit>
                {
                    new BlockLineEdit { StartLine = 2, EndLine = 2, NewText = "line2_edited" }
                },
            });
            Assert.True(ok.Ok);
            Assert.Equal("line1\nline2_edited\nline3", session.Blocks["MotorFB"].Source);
        }

        [Fact]
        public void WriteBlock_AutoRollsBackWhenCompileIntroducesNewErrors()
        {
            var session = new FakeTiaSession();
            const string original = "FUNCTION_BLOCK \"MotorFB\"\nBEGIN\n    #oRun := #iStart;\nEND_FUNCTION_BLOCK";
            session.WriteBlock("demo_V21.ap21", "MotorFB", "scl", original);
            var pipeline = new GuardedWritePipeline(session, new SnapshotManager(NewSnapshotDir()), "demo_V21.ap21");

            var result = pipeline.WriteBlock(new BlockWriteRequest
            {
                ProjectPath = "demo_V21.ap21",
                BlockName = "MotorFB",
                Content = "FUNCTION_BLOCK \"MotorFB\"\nSYNTAX_ERROR\nEND_FUNCTION_BLOCK",
            });

            Assert.False(result.Ok);
            Assert.True(result.RolledBack);
            Assert.Equal("COMPILE_ERROR_AUTO_ROLLED_BACK", result.Error?.Code);
            Assert.Equal(original, session.Blocks["MotorFB"].Source);
        }

        [Fact]
        public void UndoJournal_PersistsAcrossProcessRestartAndRestoresSnapshot()
        {
            var snapDir = NewSnapshotDir();
            var session = new FakeTiaSession();
            const string v1 = "FUNCTION_BLOCK \"PumpFB\"\nBEGIN\n    #oPump := FALSE;\nEND_FUNCTION_BLOCK";
            const string v2 = "FUNCTION_BLOCK \"PumpFB\"\nBEGIN\n    #oPump := #iRun;\nEND_FUNCTION_BLOCK";
            session.WriteBlock("demo_V21.ap21", "PumpFB", "scl", v1);

            var pipelineBeforeRestart = new GuardedWritePipeline(session, new SnapshotManager(snapDir), "demo_V21.ap21");
            var writeRes = pipelineBeforeRestart.WriteBlock(new BlockWriteRequest
            {
                ProjectPath = "demo_V21.ap21",
                BlockName = "PumpFB",
                Content = v2,
            });
            Assert.True(writeRes.Ok);
            Assert.Equal(v2, session.Blocks["PumpFB"].Source);

            // 模拟进程重启：新建全新的 SnapshotManager 与 Pipeline 读取磁盘 undo-journal.jsonl
            var pipelineAfterRestart = new GuardedWritePipeline(session, new SnapshotManager(snapDir), "demo_V21.ap21");
            var undoRes = pipelineAfterRestart.Undo("demo_V21.ap21");
            Assert.True(undoRes.Ok);
            Assert.True(undoRes.Restored);
            Assert.Equal(writeRes.SnapshotId, undoRes.SnapshotId);
            Assert.Equal(v1, session.Blocks["PumpFB"].Source);
        }

        [Fact]
        public void WriteTag_BlocksSafetyTagAndAddressConflict()
        {
            var session = new FakeTiaSession();
            session.Tags.Add(new TagInfo
            {
                TableName = "Default tag table",
                Name = "oExistingMotor",
                DataType = "Bool",
                LogicalAddress = "%Q0.0",
            });
            var pipeline = new GuardedWritePipeline(session, new SnapshotManager(NewSnapshotDir()), "demo_V21.ap21");

            var estop = pipeline.WriteTag(new TagWriteRequest
            {
                ProjectPath = "demo_V21.ap21",
                Action = "upsert",
                TagName = "iESTOP_Input",
                DataType = "Bool",
                LogicalAddress = "%I0.0",
            });
            Assert.False(estop.Ok);
            Assert.Equal("FORBIDDEN_SAFETY_TAG", estop.Error?.Code);

            var conflict = pipeline.WriteTag(new TagWriteRequest
            {
                ProjectPath = "demo_V21.ap21",
                Action = "upsert",
                TagName = "oNewValve",
                DataType = "Bool",
                LogicalAddress = "%Q0.0",
            });
            Assert.False(conflict.Ok);
            Assert.Equal("ADDRESS_CONFLICT", conflict.Error?.Code);

            var valid = pipeline.WriteTag(new TagWriteRequest
            {
                ProjectPath = "demo_V21.ap21",
                Action = "upsert",
                TagName = "oNewValve",
                DataType = "Bool",
                LogicalAddress = "%Q0.1",
            });
            Assert.True(valid.Ok);
            Assert.NotNull(valid.SnapshotId);
        }

        [Fact]
        public void Undo_RestoresTagSnapshotAfterUpsertAndDelete()
        {
            var snapDir = NewSnapshotDir();
            var session = new FakeTiaSession();
            session.Tags.Add(new TagInfo
            {
                TableName = "Default tag table",
                Name = "oExistingMotor",
                DataType = "Bool",
                LogicalAddress = "%Q0.0",
                Comment = "主电机",
            });
            var snapshots = new SnapshotManager(snapDir);
            var pipeline = new GuardedWritePipeline(session, snapshots, "demo_V21.ap21");

            // 1. 新增标签后回滚 → 删除新增标签，绝不触发 WriteBlock
            var insertRes = pipeline.WriteTag(new TagWriteRequest
            {
                ProjectPath = "demo_V21.ap21",
                Action = "upsert",
                TableName = "Default tag table",
                TagName = "oTempValve",
                DataType = "Bool",
                LogicalAddress = "%Q0.1",
            });
            Assert.True(insertRes.Ok);
            Assert.Contains(session.Tags, t => t.Name == "oTempValve");
            var journalAfterInsert = snapshots.ReadJournal();
            Assert.EndsWith(".json", journalAfterInsert[^1].PayloadFile, StringComparison.OrdinalIgnoreCase);

            var undoInsert = pipeline.Undo("demo_V21.ap21", insertRes.SnapshotId);
            Assert.True(undoInsert.Ok);
            Assert.True(undoInsert.Restored);
            Assert.DoesNotContain(session.Tags, t => t.Name == "oTempValve");
            Assert.Single(session.Tags, t => t.Name == "oExistingMotor");
            Assert.Equal(0, session.WriteBlockCalls);

            // 2. 更新已有标签后回滚 → 恢复原地址与类型
            var updateRes = pipeline.WriteTag(new TagWriteRequest
            {
                ProjectPath = "demo_V21.ap21",
                Action = "upsert",
                TableName = "Default tag table",
                TagName = "oExistingMotor",
                DataType = "Int",
                LogicalAddress = "%QW2",
                Comment = "已修改",
            });
            Assert.True(updateRes.Ok);

            var undoUpdate = pipeline.Undo("demo_V21.ap21", updateRes.SnapshotId);
            Assert.True(undoUpdate.Ok);
            var restoredAfterUpdate = Assert.Single(session.Tags, t => t.Name == "oExistingMotor");
            Assert.Equal("Bool", restoredAfterUpdate.DataType);
            Assert.Equal("%Q0.0", restoredAfterUpdate.LogicalAddress);
            Assert.Equal("主电机", restoredAfterUpdate.Comment);
            Assert.Equal(0, session.WriteBlockCalls);

            // 3. 删除已有标签后回滚 → 重建原标签
            var deleteRes = pipeline.WriteTag(new TagWriteRequest
            {
                ProjectPath = "demo_V21.ap21",
                Action = "delete",
                TableName = "Default tag table",
                TagName = "oExistingMotor",
            });
            Assert.True(deleteRes.Ok);
            Assert.Empty(session.Tags);

            var undoDelete = pipeline.Undo("demo_V21.ap21", deleteRes.SnapshotId);
            Assert.True(undoDelete.Ok);
            var restoredAfterDelete = Assert.Single(session.Tags, t => t.Name == "oExistingMotor");
            Assert.Equal("%Q0.0", restoredAfterDelete.LogicalAddress);
            Assert.Equal(0, session.WriteBlockCalls);
        }

        [Fact]
        public void WriteBlock_RejectsLineEditsWhenSourceFormatMismatchesRequestFormat()
        {
            var session = new FakeTiaSession();
            const string originalXml = "<Document><Engineering version=\"V21\" /><SW.Blocks.FB ID=\"0\" /></Document>";
            session.WriteBlock("demo_V21.ap21", "ConveyorLadFB", "xml", originalXml);
            var writesBefore = session.WriteBlockCalls;

            var pipeline = new GuardedWritePipeline(session, new SnapshotManager(NewSnapshotDir()), "demo_V21.ap21");
            var res = pipeline.WriteBlock(new BlockWriteRequest
            {
                ProjectPath = "demo_V21.ap21",
                BlockName = "ConveyorLadFB",
                Format = "scl",
                Edits = new List<BlockLineEdit>
                {
                    new BlockLineEdit { StartLine = 1, EndLine = 1, NewText = "// corrupted" }
                },
            });

            Assert.False(res.Ok);
            Assert.Equal("FORMAT_MISMATCH", res.Error?.Code);
            Assert.Equal(originalXml, session.Blocks["ConveyorLadFB"].Source);
            Assert.Equal(writesBefore, session.WriteBlockCalls);
        }

        [Fact]
        public void TiaOpennessSession_WritesUtf8WithoutBomAndRequiresRunningProcessByDefault()
        {
            var tmpFile = Path.Combine(Path.GetTempPath(), $"tiamcp_bom_{Guid.NewGuid():N}.scl");
            try
            {
                TiaOpennessSession.WriteBlockPayloadFile(tmpFile, "FUNCTION_BLOCK \"FB1\"\nBEGIN\nEND_FUNCTION_BLOCK");
                var bytes = File.ReadAllBytes(tmpFile);
                Assert.True(bytes.Length >= 3);
                Assert.False(bytes[0] == 0xEF && bytes[1] == 0xBB && bytes[2] == 0xBF);
            }
            finally
            {
                if (File.Exists(tmpFile))
                    File.Delete(tmpFile);
            }

            var ex = TiaOpennessSession.CreateMissingTiaProcessException();
            Assert.Contains("请先打开 TIA Portal V21 工程", ex.Message);
        }
    }
}
