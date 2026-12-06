using System;
using System.Collections.Generic;
using System.IO;
using System.Xml.Linq;
using TiaMcp.CartGen;
using TiaMcp.Contracts;
using TiaMcp.Server;
using TiaMcp.Server.Safety;
using Xunit;

namespace TiaMcp.Tests
{
    public sealed class Ob1WireCartGenAndValidatorTests
    {
        [Fact]
        public void Ob1WireFb_GeneratesMasterIoAndMainOb1AndBlocksFailSafe()
        {
            var scl = Ob1SclGenerator.GenerateCombinedScl(new[] { "IO_Map_MotorCtrl", "ConveyorFB" });
            Assert.Contains("FUNCTION_BLOCK \"MasterIO\"", scl);
            Assert.Contains("ioMap_MotorCtrl : \"IO_Map_MotorCtrl\";", scl);
            Assert.Contains("inst_ConveyorFB : \"ConveyorFB\";", scl);
            Assert.Contains("ORGANIZATION_BLOCK \"Main\"", scl);
            Assert.Contains("\"MasterIO_DB\"();", scl);

            Assert.Throws<InvalidOperationException>(() => Ob1SclGenerator.GenerateCombinedScl(new[] { "F_SafetyBlock" }));

            var session = new FakeTiaSession();
            var snapDir = Path.Combine(Path.GetTempPath(), $"tiamcp_ob1_{Guid.NewGuid():N}");
            var pipeline = new GuardedWritePipeline(session, new SnapshotManager(snapDir), "demo_V21.ap21");
            var res = pipeline.WireFbToOb1(new Ob1WireRequest
            {
                ProjectPath = "demo_V21.ap21",
                FbNames = new List<string> { "ConveyorFB" },
            });
            Assert.True(res.Ok);
            Assert.True(session.Blocks.ContainsKey("Main"));
        }

        [Fact]
        public void CartGen_GeneratesValidV21SimaticMlXmlAndIoManifest()
        {
            const string json = @"{
                ""blockName"": ""MotorStartStop"",
                ""blockNumber"": 201,
                ""interface"": {
                    ""inputs"": [
                        { ""name"": ""iStart"", ""type"": ""Bool"", ""comment"": ""启动"", ""address"": ""%I0.0"" },
                        { ""name"": ""iStop"", ""type"": ""Bool"", ""comment"": ""急停"", ""address"": ""%I0.1"" }
                    ],
                    ""outputs"": [
                        { ""name"": ""oMotor"", ""type"": ""Bool"", ""comment"": ""电机"", ""address"": ""%Q0.0"" }
                    ],
                    ""local"": []
                },
                ""networks"": [
                    {
                        ""title"": ""启动延时"",
                        ""comment"": ""急停常闭串联延时启动"",
                        ""elements"": [
                            { ""type"": ""normally_open"", ""operand"": ""iStart"" },
                            { ""type"": ""normally_closed"", ""operand"": ""iStop"" },
                            { ""type"": ""timer_on_delay"", ""timer_instance"": ""IEC_Timer_0"", ""preset_time"": ""T#3S"" },
                            { ""type"": ""coil"", ""operand"": ""oMotor"" }
                        ]
                    }
                ]
            }";

            var result = SimaticMlGenerator.GenerateFromJson(json);
            Assert.Equal("MotorStartStop", result.BlockName);
            Assert.Equal(1, result.NetworkCount);
            Assert.Contains("V21", result.SimaticMlXml);
            Assert.Contains("IEC_Timer_0", result.SimaticMlXml);
            Assert.Contains("%Q0.0", result.IoMapJson);

            // 验证输出的 XML 合法可解析
            var doc = XDocument.Parse(result.SimaticMlXml);
            Assert.Equal("Document", doc.Root?.Name.LocalName);
        }

        [Fact]
        public void CartGen_RejectsPathTraversalAndInvalidCoilTarget()
        {
            const string badBlockName = @"{
                ""blockName"": ""../evil"",
                ""blockNumber"": 100,
                ""interface"": { ""inputs"": [], ""outputs"": [] },
                ""networks"": [{ ""title"": ""N1"", ""elements"": [{ ""type"": ""coil"", ""operand"": ""x"" }] }]
            }";
            Assert.Throws<InvalidDataException>(() => SimaticMlGenerator.GenerateFromJson(badBlockName));

            const string coilDrivesInput = @"{
                ""blockName"": ""BadCoil"",
                ""blockNumber"": 100,
                ""interface"": {
                    ""inputs"": [{ ""name"": ""iStart"", ""type"": ""Bool"", ""comment"": """", ""address"": ""%I0.0"" }],
                    ""outputs"": [{ ""name"": ""oMotor"", ""type"": ""Bool"", ""comment"": """", ""address"": ""%Q0.0"" }]
                },
                ""networks"": [{ ""title"": ""N1"", ""elements"": [{ ""type"": ""coil"", ""operand"": ""iStart"" }] }]
            }";
            Assert.Throws<InvalidDataException>(() => SimaticMlGenerator.GenerateFromJson(coilDrivesInput));
        }

        [Fact]
        public void CommandValidator_EnforcesTargetPathAndLegacyAssertions()
        {
            Assert.True(CommandValidator.ValidateProjectPath("demo_V21.ap21", "demo_V21.ap21").IsValid);
            Assert.False(CommandValidator.ValidateProjectPath("other.ap21", "demo_V21.ap21").IsValid);
            Assert.False(CommandValidator.ValidateProjectPath("legacy.ap18").IsValid);
            Assert.True(CommandValidator.ValidateTargetIp("192.168.0.1").IsValid);
            Assert.False(CommandValidator.ValidateTargetIp("999.0.0.1").IsValid);
            Assert.True(CommandValidator.ValidateTimeout(60).IsValid);
            Assert.False(CommandValidator.ValidateTimeout(-1).IsValid);
            Assert.False(CommandValidator.ValidateTimeout(3601).IsValid);
        }

        [Fact]
        public void DownloadInterfaceSelector_PrioritizesPlcsimSoftbus()
        {
            var interfaces = new[]
            {
                "Intel(R) Ethernet Connection",
                "Siemens PLCSIM Virtual Ethernet Adapter",
                "PLCSIM",
                "Realtek PCIe GbE"
            };
            var selected = DownloadInterfaceSelector.FilterAndOrder(interfaces, x => x);
            Assert.Equal(2, selected.Count);
            Assert.Equal("PLCSIM", selected[0]);
            Assert.Equal("Siemens PLCSIM Virtual Ethernet Adapter", selected[1]);
        }

        [Fact]
        public void DoctorRunner_ProducesStructuredReportWithoutLaunchingTia()
        {
            var opts = CliOptions.Parse(new[] { "--doctor", "--project-path", "demo_V21.ap21" });
            var report = DoctorRunner.Run(opts);
            Assert.Equal("V21", report.TiaVersion);
            Assert.False(report.AllowWrite);
            Assert.NotEmpty(report.Checks);
        }
    }
}
