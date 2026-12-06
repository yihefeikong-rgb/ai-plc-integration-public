using System;
using System.Collections.Generic;
using System.Text.Json.Serialization;

namespace TiaMcp.Contracts
{
    public sealed class ErrorModel
    {
        [JsonPropertyName("code")]
        public string Code { get; set; } = string.Empty;

        [JsonPropertyName("message")]
        public string Message { get; set; } = string.Empty;

        [JsonPropertyName("detail")]
        public string? Detail { get; set; }
    }

    public sealed class CompileMessage
    {
        [JsonPropertyName("severity")]
        public string Severity { get; set; } = "Info";

        [JsonPropertyName("path")]
        public string Path { get; set; } = string.Empty;

        [JsonPropertyName("description")]
        public string Description { get; set; } = string.Empty;

        [JsonPropertyName("line")]
        public int? Line { get; set; }
    }

    public sealed class CompileReport
    {
        [JsonPropertyName("success")]
        public bool Success { get; set; }

        [JsonPropertyName("state")]
        public string State { get; set; } = "Unknown";

        [JsonPropertyName("errorCount")]
        public int ErrorCount { get; set; }

        [JsonPropertyName("warningCount")]
        public int WarningCount { get; set; }

        [JsonPropertyName("messages")]
        public List<CompileMessage> Messages { get; set; } = new List<CompileMessage>();
    }

    public sealed class DeviceInfo
    {
        [JsonPropertyName("name")]
        public string Name { get; set; } = string.Empty;

        [JsonPropertyName("typeIdentifier")]
        public string TypeIdentifier { get; set; } = string.Empty;

        [JsonPropertyName("rack")]
        public int Rack { get; set; }

        [JsonPropertyName("slot")]
        public int Slot { get; set; }

        [JsonPropertyName("hasPlcSoftware")]
        public bool HasPlcSoftware { get; set; }
    }

    public sealed class ProjectInspectResult
    {
        [JsonPropertyName("connected")]
        public bool Connected { get; set; }

        [JsonPropertyName("projectName")]
        public string ProjectName { get; set; } = string.Empty;

        [JsonPropertyName("projectPath")]
        public string ProjectPath { get; set; } = string.Empty;

        [JsonPropertyName("tiaVersion")]
        public string TiaVersion { get; set; } = "V21";

        [JsonPropertyName("readOnlyMode")]
        public bool ReadOnlyMode { get; set; } = true;

        [JsonPropertyName("devices")]
        public List<DeviceInfo> Devices { get; set; } = new List<DeviceInfo>();
    }

    public sealed class BlockSummary
    {
        [JsonPropertyName("name")]
        public string Name { get; set; } = string.Empty;

        [JsonPropertyName("number")]
        public int Number { get; set; }

        [JsonPropertyName("blockType")]
        public string BlockType { get; set; } = string.Empty;

        [JsonPropertyName("programmingLanguage")]
        public string ProgrammingLanguage { get; set; } = string.Empty;

        [JsonPropertyName("isFailSafe")]
        public bool IsFailSafe { get; set; }
    }

    public sealed class TagInfo
    {
        [JsonPropertyName("tableName")]
        public string TableName { get; set; } = "Default tag table";

        [JsonPropertyName("name")]
        public string Name { get; set; } = string.Empty;

        [JsonPropertyName("dataType")]
        public string DataType { get; set; } = "Bool";

        [JsonPropertyName("logicalAddress")]
        public string LogicalAddress { get; set; } = string.Empty;

        [JsonPropertyName("comment")]
        public string Comment { get; set; } = string.Empty;
    }

    public sealed class UdtInfo
    {
        [JsonPropertyName("name")]
        public string Name { get; set; } = string.Empty;

        [JsonPropertyName("isFailSafe")]
        public bool IsFailSafe { get; set; }

        [JsonPropertyName("xmlContent")]
        public string XmlContent { get; set; } = string.Empty;
    }

    public sealed class PlcReadResult
    {
        [JsonPropertyName("kind")]
        public string Kind { get; set; } = string.Empty;

        [JsonPropertyName("blocks")]
        public List<BlockSummary> Blocks { get; set; } = new List<BlockSummary>();

        [JsonPropertyName("tags")]
        public List<TagInfo> Tags { get; set; } = new List<TagInfo>();

        [JsonPropertyName("udts")]
        public List<UdtInfo> Udts { get; set; } = new List<UdtInfo>();

        [JsonPropertyName("watchTables")]
        public List<string> WatchTables { get; set; } = new List<string>();

        [JsonPropertyName("crossReferences")]
        public List<string> CrossReferences { get; set; } = new List<string>();

        [JsonPropertyName("source")]
        public string? Source { get; set; }

        [JsonPropertyName("contentHash")]
        public string? ContentHash { get; set; }
    }

    public sealed class BlockLineEdit
    {
        private string _newText = string.Empty;

        [JsonPropertyName("startLine")]
        public int StartLine { get; set; }

        [JsonPropertyName("endLine")]
        public int EndLine { get; set; }

        [JsonPropertyName("newText")]
        public string NewText
        {
            get => _newText;
            set => _newText = value ?? string.Empty;
        }

        [JsonPropertyName("replacement")]
        public string? Replacement
        {
            get => null;
            set
            {
                if (value != null)
                    _newText = value;
            }
        }
    }

    public sealed class BlockWriteRequest
    {
        [JsonPropertyName("projectPath")]
        public string ProjectPath { get; set; } = string.Empty;

        [JsonPropertyName("blockName")]
        public string BlockName { get; set; } = string.Empty;

        [JsonPropertyName("format")]
        public string Format { get; set; } = "scl";

        [JsonPropertyName("content")]
        public string? Content { get; set; }

        [JsonPropertyName("edits")]
        public List<BlockLineEdit>? Edits { get; set; }

        [JsonPropertyName("expectedHash")]
        public string? ExpectedHash { get; set; }

        [JsonPropertyName("programmingLanguage")]
        public string? ProgrammingLanguage { get; set; }
    }

    public sealed class BlockWriteResult
    {
        [JsonPropertyName("ok")]
        public bool Ok { get; set; }

        [JsonPropertyName("blockName")]
        public string BlockName { get; set; } = string.Empty;

        [JsonPropertyName("snapshotId")]
        public string? SnapshotId { get; set; }

        [JsonPropertyName("rolledBack")]
        public bool RolledBack { get; set; }

        [JsonPropertyName("newContentHash")]
        public string? NewContentHash { get; set; }

        [JsonPropertyName("compileReport")]
        public CompileReport? CompileReport { get; set; }

        [JsonPropertyName("error")]
        public ErrorModel? Error { get; set; }
    }

    public sealed class TagWriteRequest
    {
        [JsonPropertyName("projectPath")]
        public string ProjectPath { get; set; } = string.Empty;

        [JsonPropertyName("action")]
        public string Action { get; set; } = "upsert";

        [JsonPropertyName("tableName")]
        public string TableName { get; set; } = "Default tag table";

        [JsonPropertyName("tagName")]
        public string TagName { get; set; } = string.Empty;

        [JsonPropertyName("dataType")]
        public string DataType { get; set; } = "Bool";

        [JsonPropertyName("logicalAddress")]
        public string LogicalAddress { get; set; } = string.Empty;

        [JsonPropertyName("comment")]
        public string Comment { get; set; } = string.Empty;
    }

    public sealed class TagWriteResult
    {
        [JsonPropertyName("ok")]
        public bool Ok { get; set; }

        [JsonPropertyName("action")]
        public string Action { get; set; } = string.Empty;

        [JsonPropertyName("tagName")]
        public string TagName { get; set; } = string.Empty;

        [JsonPropertyName("snapshotId")]
        public string? SnapshotId { get; set; }

        [JsonPropertyName("error")]
        public ErrorModel? Error { get; set; }
    }

    public sealed class Ob1WireRequest
    {
        [JsonPropertyName("projectPath")]
        public string ProjectPath { get; set; } = string.Empty;

        [JsonPropertyName("fbNames")]
        public List<string> FbNames { get; set; } = new List<string>();
    }

    public sealed class Ob1WireResult
    {
        [JsonPropertyName("ok")]
        public bool Ok { get; set; }

        [JsonPropertyName("wiredFbs")]
        public List<string> WiredFbs { get; set; } = new List<string>();

        [JsonPropertyName("generatedScl")]
        public string GeneratedScl { get; set; } = string.Empty;

        [JsonPropertyName("snapshotId")]
        public string? SnapshotId { get; set; }

        [JsonPropertyName("rolledBack")]
        public bool RolledBack { get; set; }

        [JsonPropertyName("compileReport")]
        public CompileReport? CompileReport { get; set; }

        [JsonPropertyName("error")]
        public ErrorModel? Error { get; set; }
    }

    public sealed class SaveOrArchiveResult
    {
        [JsonPropertyName("ok")]
        public bool Ok { get; set; }

        [JsonPropertyName("action")]
        public string Action { get; set; } = "save";

        [JsonPropertyName("archivePath")]
        public string? ArchivePath { get; set; }

        [JsonPropertyName("error")]
        public ErrorModel? Error { get; set; }
    }

    public sealed class SnapshotRecord
    {
        [JsonPropertyName("snapshotId")]
        public string SnapshotId { get; set; } = string.Empty;

        [JsonPropertyName("timestampUtc")]
        public string TimestampUtc { get; set; } = string.Empty;

        [JsonPropertyName("operation")]
        public string Operation { get; set; } = string.Empty;

        [JsonPropertyName("targetName")]
        public string TargetName { get; set; } = string.Empty;

        [JsonPropertyName("format")]
        public string Format { get; set; } = "scl";

        [JsonPropertyName("existedBefore")]
        public bool ExistedBefore { get; set; }

        [JsonPropertyName("contentHash")]
        public string ContentHash { get; set; } = string.Empty;

        [JsonPropertyName("payloadFile")]
        public string PayloadFile { get; set; } = string.Empty;

        [JsonPropertyName("undone")]
        public bool Undone { get; set; }
    }

    public sealed class UndoResult
    {
        [JsonPropertyName("ok")]
        public bool Ok { get; set; }

        [JsonPropertyName("snapshotId")]
        public string? SnapshotId { get; set; }

        [JsonPropertyName("targetName")]
        public string? TargetName { get; set; }

        [JsonPropertyName("restored")]
        public bool Restored { get; set; }

        [JsonPropertyName("error")]
        public ErrorModel? Error { get; set; }
    }

    public sealed class SnapshotSummary
    {
        [JsonPropertyName("snapshotId")]
        public string SnapshotId { get; set; } = string.Empty;

        [JsonPropertyName("timestampUtc")]
        public string TimestampUtc { get; set; } = string.Empty;

        [JsonPropertyName("operation")]
        public string Operation { get; set; } = string.Empty;

        [JsonPropertyName("targetName")]
        public string TargetName { get; set; } = string.Empty;

        [JsonPropertyName("format")]
        public string Format { get; set; } = "scl";

        [JsonPropertyName("existedBefore")]
        public bool ExistedBefore { get; set; }

        [JsonPropertyName("contentHash")]
        public string ContentHash { get; set; } = string.Empty;

        [JsonPropertyName("undone")]
        public bool Undone { get; set; }
    }

    public sealed class SnapshotListResult
    {
        [JsonPropertyName("ok")]
        public bool Ok { get; set; } = true;

        [JsonPropertyName("totalCount")]
        public int TotalCount { get; set; }

        [JsonPropertyName("returnedCount")]
        public int ReturnedCount { get; set; }

        [JsonPropertyName("includeUndone")]
        public bool IncludeUndone { get; set; }

        [JsonPropertyName("snapshots")]
        public List<SnapshotSummary> Snapshots { get; set; } = new List<SnapshotSummary>();
    }

    public sealed class TiaAuditRecord
    {
        [JsonPropertyName("timestampUtc")]
        public string TimestampUtc { get; set; } = string.Empty;

        [JsonPropertyName("phase")]
        public string Phase { get; set; } = "outcome";

        [JsonPropertyName("operation")]
        public string Operation { get; set; } = string.Empty;

        [JsonPropertyName("target")]
        public string Target { get; set; } = string.Empty;

        [JsonPropertyName("projectPath")]
        public string ProjectPath { get; set; } = string.Empty;

        [JsonPropertyName("ok")]
        public bool? Ok { get; set; }

        [JsonPropertyName("errorCode")]
        public string? ErrorCode { get; set; }

        [JsonPropertyName("errorMessage")]
        public string? ErrorMessage { get; set; }

        [JsonPropertyName("snapshotId")]
        public string? SnapshotId { get; set; }

        [JsonPropertyName("rolledBack")]
        public bool RolledBack { get; set; }
    }

    public sealed class DoctorCheckItem
    {
        [JsonPropertyName("name")]
        public string Name { get; set; } = string.Empty;

        [JsonPropertyName("ok")]
        public bool Ok { get; set; }

        [JsonPropertyName("detail")]
        public string Detail { get; set; } = string.Empty;
    }

    public sealed class DoctorReport
    {
        [JsonPropertyName("ready")]
        public bool Ready { get; set; }

        [JsonPropertyName("tiaVersion")]
        public string TiaVersion { get; set; } = "V21";

        [JsonPropertyName("runtime")]
        public string Runtime { get; set; } = string.Empty;

        [JsonPropertyName("is64BitProcess")]
        public bool Is64BitProcess { get; set; }

        [JsonPropertyName("allowWrite")]
        public bool AllowWrite { get; set; }

        [JsonPropertyName("checks")]
        public List<DoctorCheckItem> Checks { get; set; } = new List<DoctorCheckItem>();
    }

    public sealed class McpToolAnnotation
    {
        [JsonPropertyName("readOnlyHint")]
        public bool ReadOnlyHint { get; set; }

        [JsonPropertyName("destructiveHint")]
        public bool DestructiveHint { get; set; }

        [JsonPropertyName("idempotentHint")]
        public bool IdempotentHint { get; set; }

        [JsonPropertyName("openWorldHint")]
        public bool OpenWorldHint { get; set; }
    }

    public sealed class McpToolDescriptor
    {
        [JsonPropertyName("name")]
        public string Name { get; set; } = string.Empty;

        [JsonPropertyName("description")]
        public string Description { get; set; } = string.Empty;

        [JsonPropertyName("inputSchema")]
        public Dictionary<string, object> InputSchema { get; set; } = new Dictionary<string, object>();

        [JsonPropertyName("annotations")]
        public McpToolAnnotation Annotations { get; set; } = new McpToolAnnotation();
    }
}
