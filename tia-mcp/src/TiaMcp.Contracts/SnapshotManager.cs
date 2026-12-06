using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.Json;

namespace TiaMcp.Contracts
{
    /// <summary>
    /// 持久化写前快照与跨进程重启 UndoJournal（借鉴 Herzog-GmbH/herzog-tia-mcp）。
    /// </summary>
    public sealed class SnapshotManager
    {
        private readonly string _snapshotDir;
        private readonly string _journalPath;
        private readonly string _auditPath;
        private readonly object _sync = new object();

        private static readonly JsonSerializerOptions JsonOpts = new JsonSerializerOptions
        {
            PropertyNamingPolicy = JsonNamingPolicy.CamelCase,
            WriteIndented = false,
        };

        public SnapshotManager(string snapshotDir)
        {
            if (string.IsNullOrWhiteSpace(snapshotDir))
                throw new ArgumentException("snapshotDir cannot be empty", nameof(snapshotDir));
            _snapshotDir = Path.GetFullPath(snapshotDir);
            _journalPath = Path.Combine(_snapshotDir, "undo-journal.jsonl");
            _auditPath = Path.Combine(_snapshotDir, "tia-audit.jsonl");
        }

        public string SnapshotDirectory => _snapshotDir;
        public string AuditLogPath => _auditPath;

        public SnapshotRecord CreateSnapshot(
            string operation,
            string targetName,
            string format,
            bool existedBefore,
            string? previousContent)
        {
            lock (_sync)
            {
                Directory.CreateDirectory(_snapshotDir);
                var id = $"{DateTime.UtcNow:yyyyMMddHHmmssfff}-{Guid.NewGuid().ToString("N").Substring(0, 8)}";
                var safeTarget = SanitizeFileName(targetName);
                var ext = string.Equals(format, "xml", StringComparison.OrdinalIgnoreCase)
                    ? "xml"
                    : (string.Equals(format, "json", StringComparison.OrdinalIgnoreCase) ? "json" : "scl");
                var payloadName = $"{id}_{safeTarget}.{ext}";
                var payloadFullPath = Path.Combine(_snapshotDir, payloadName);

                var body = previousContent ?? string.Empty;
                File.WriteAllText(payloadFullPath, body, new UTF8Encoding(false));

                var record = new SnapshotRecord
                {
                    SnapshotId = id,
                    TimestampUtc = DateTime.UtcNow.ToString("O"),
                    Operation = operation,
                    TargetName = targetName,
                    Format = format,
                    ExistedBefore = existedBefore,
                    ContentHash = OptimisticLockGuard.ComputeContentHash(body),
                    PayloadFile = payloadName,
                    Undone = false,
                };

                AppendRecord(record);
                return record;
            }
        }

        public List<SnapshotRecord> ReadJournal()
        {
            lock (_sync)
            {
                if (!File.Exists(_journalPath))
                    return new List<SnapshotRecord>();

                var records = new List<SnapshotRecord>();
                foreach (var line in File.ReadAllLines(_journalPath, Encoding.UTF8))
                {
                    var trimmed = line.Trim();
                    if (string.IsNullOrEmpty(trimmed))
                        continue;
                    var item = JsonSerializer.Deserialize<SnapshotRecord>(trimmed, JsonOpts);
                    if (item != null)
                        records.Add(item);
                }
                return records;
            }
        }

        public (SnapshotRecord? Record, string? Content) ResolveForUndo(string? snapshotId = null)
        {
            lock (_sync)
            {
                var records = ReadJournal();
                SnapshotRecord? target = string.IsNullOrWhiteSpace(snapshotId)
                    ? records.LastOrDefault(r => !r.Undone)
                    : records.LastOrDefault(r => string.Equals(r.SnapshotId, snapshotId, StringComparison.Ordinal));

                if (target == null)
                    return (null, null);

                var payloadPath = Path.Combine(_snapshotDir, target.PayloadFile);
                var content = File.Exists(payloadPath) ? File.ReadAllText(payloadPath, Encoding.UTF8) : string.Empty;
                return (target, content);
            }
        }

        public SnapshotListResult ListSnapshots(int limit = 20, bool includeUndone = false)
        {
            lock (_sync)
            {
                var safeLimit = limit <= 0 ? 20 : Math.Min(limit, 200);
                var records = ReadJournal();
                IEnumerable<SnapshotRecord> filtered = includeUndone
                    ? records
                    : records.Where(r => !r.Undone);

                var filteredList = filtered.ToList();
                var recent = Enumerable.Reverse(filteredList)
                    .Take(safeLimit)
                    .Select(r => new SnapshotSummary
                    {
                        SnapshotId = r.SnapshotId,
                        TimestampUtc = r.TimestampUtc,
                        Operation = r.Operation,
                        TargetName = r.TargetName,
                        Format = r.Format,
                        ExistedBefore = r.ExistedBefore,
                        ContentHash = r.ContentHash,
                        Undone = r.Undone,
                    })
                    .ToList();

                return new SnapshotListResult
                {
                    Ok = true,
                    TotalCount = filteredList.Count,
                    ReturnedCount = recent.Count,
                    IncludeUndone = includeUndone,
                    Snapshots = recent,
                };
            }
        }

        public void AppendAuditRecord(TiaAuditRecord entry)
        {
            if (entry == null)
                throw new ArgumentNullException(nameof(entry));
            lock (_sync)
            {
                Directory.CreateDirectory(_snapshotDir);
                if (string.IsNullOrWhiteSpace(entry.TimestampUtc))
                    entry.TimestampUtc = DateTime.UtcNow.ToString("O");
                var line = JsonSerializer.Serialize(entry, JsonOpts) + "\n";
                File.AppendAllText(_auditPath, line, new UTF8Encoding(false));
            }
        }

        public void MarkUndone(string snapshotId)
        {
            lock (_sync)
            {
                var records = ReadJournal();
                foreach (var rec in records)
                {
                    if (string.Equals(rec.SnapshotId, snapshotId, StringComparison.Ordinal))
                        rec.Undone = true;
                }
                RewriteJournalAtomically(records);
            }
        }

        private void AppendRecord(SnapshotRecord record)
        {
            var line = JsonSerializer.Serialize(record, JsonOpts) + "\n";
            File.AppendAllText(_journalPath, line, new UTF8Encoding(false));
        }

        private void RewriteJournalAtomically(List<SnapshotRecord> records)
        {
            Directory.CreateDirectory(_snapshotDir);
            var tmp = _journalPath + ".tmp";
            var sb = new StringBuilder();
            foreach (var rec in records)
                sb.AppendLine(JsonSerializer.Serialize(rec, JsonOpts));
            File.WriteAllText(tmp, sb.ToString(), new UTF8Encoding(false));
            if (File.Exists(_journalPath))
                File.Delete(_journalPath);
            File.Move(tmp, _journalPath);
        }

        private static string SanitizeFileName(string raw)
        {
            var invalid = Path.GetInvalidFileNameChars();
            var chars = (raw ?? "target").Select(c => invalid.Contains(c) ? '_' : c).ToArray();
            return new string(chars);
        }
    }
}
