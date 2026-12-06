"""LAD AST — 强类型梯形图抽象语法树（迁移自 tia-mcp/lad_ast.py）。"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, cast


class ContactPolarity(StrEnum):
    NO = "normally_open"
    NC = "normally_closed"


class CoilKind(StrEnum):
    OUT = "coil"
    SET = "coil_set"
    RESET = "coil_reset"


class TimerType(StrEnum):
    TON = "TON"
    TOF = "TOF"
    TP = "TP"


class CounterType(StrEnum):
    CTU = "CTU"
    CTD = "CTD"


class ComparatorOp(StrEnum):
    EQ = "EQ"
    NE = "NE"
    GT = "GT"
    GE = "GE"
    LT = "LT"
    LE = "LE"


class MathOp(StrEnum):
    ADD = "ADD"
    SUB = "SUB"
    MUL = "MUL"
    DIV = "DIV"
    MOD = "MOD"
    NEG = "NEG"


class VarScope(StrEnum):
    INPUT = "INPUT"
    OUTPUT = "OUTPUT"
    INOUT = "IN_OUT"
    STATIC = "STATIC"
    TEMP = "TEMP"
    GLOBAL = "GLOBAL"


@dataclass
class OperandRef:
    name: str = ""
    address: str = ""
    data_type: str = "Bool"
    scope: VarScope = VarScope.STATIC
    comment: str = ""

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"name": self.name, "data_type": self.data_type}
        if self.address:
            data["address"] = self.address
        if self.comment:
            data["comment"] = self.comment
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> OperandRef:
        raw_scope = data.get("scope")
        return cls(
            name=str(data.get("name", "")),
            address=str(data.get("address", "")),
            data_type=str(data.get("data_type", "Bool")),
            scope=VarScope(str(raw_scope)) if raw_scope else VarScope.STATIC,
            comment=str(data.get("comment", "")),
        )


@dataclass
class InterfaceVariable:
    name: str
    data_type: str = "Bool"
    comment: str = ""
    address: str = ""

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "name": self.name,
            "type": self.data_type,
            "comment": self.comment,
        }
        if self.address:
            data["address"] = self.address
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> InterfaceVariable:
        return cls(
            name=str(data["name"]),
            data_type=str(data.get("type", data.get("data_type", "Bool"))),
            comment=str(data.get("comment", "")),
            address=str(data.get("address", "")),
        )


@dataclass
class LadderElement:
    type: str = "element"
    comment: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"type": self.type}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> LadderElement:
        etype = str(data.get("type", ""))
        if etype in ("normally_open", "normally_closed"):
            return Contact.from_dict(data)
        if etype in ("coil", "coil_set", "coil_reset"):
            return Coil.from_dict(data)
        if etype == "branch":
            return Branch.from_dict(data)
        if etype in ("timer", "timer_on_delay", "timer_off_delay"):
            return Timer.from_dict(data)
        if etype == "counter":
            return Counter.from_dict(data)
        if etype in ("EQ", "NE", "GT", "GE", "LT", "LE"):
            return Comparator.from_dict(data)
        if etype in ("ADD", "SUB", "MUL", "DIV", "MOD", "NEG"):
            return MathElement.from_dict(data)
        if etype == "move":
            return MoveElement.from_dict(data)
        if etype == "box":
            return BoxCall.from_dict(data)
        if etype == "empty":
            return EmptyElement()
        return cls(type=etype, comment=str(data.get("comment", "")))


@dataclass
class Contact(LadderElement):
    type: str = "normally_open"
    polarity: ContactPolarity = ContactPolarity.NO
    operand: OperandRef = field(default_factory=OperandRef)

    def __post_init__(self) -> None:
        if self.type == "normally_closed":
            self.polarity = ContactPolarity.NC

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": self.polarity.value,
            "operand": self.operand.name,
            "comment": self.comment,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Contact:
        polarity = ContactPolarity(str(data.get("type", "normally_open")))
        return cls(
            type=polarity.value,
            polarity=polarity,
            operand=OperandRef(name=str(data.get("operand", ""))),
            comment=str(data.get("comment", "")),
        )


@dataclass
class Coil(LadderElement):
    type: str = "coil"
    kind: CoilKind = CoilKind.OUT
    operand: OperandRef = field(default_factory=OperandRef)

    def __post_init__(self) -> None:
        kind_map = {
            "coil": CoilKind.OUT,
            "coil_set": CoilKind.SET,
            "coil_reset": CoilKind.RESET,
        }
        self.kind = kind_map.get(self.type, CoilKind.OUT)

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": self.type,
            "operand": self.operand.name,
            "comment": self.comment,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Coil:
        etype = str(data.get("type", "coil"))
        kind_map = {
            "coil": CoilKind.OUT,
            "coil_set": CoilKind.SET,
            "coil_reset": CoilKind.RESET,
        }
        return cls(
            type=etype,
            kind=kind_map.get(etype, CoilKind.OUT),
            operand=OperandRef(name=str(data.get("operand", ""))),
            comment=str(data.get("comment", "")),
        )


def _empty_paths() -> list[list[LadderElement]]:
    return []


def _empty_elements() -> list[LadderElement]:
    return []


def _empty_networks() -> list[LadderNetwork]:
    return []


def _empty_vars() -> list[InterfaceVariable]:
    return []


def _empty_str_dict() -> dict[str, str]:
    return {}


@dataclass
class Branch(LadderElement):
    type: str = "branch"
    paths: list[list[LadderElement]] = field(default_factory=_empty_paths)

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": "branch",
            "paths": [[el.to_dict() for el in path] for path in self.paths],
            "comment": self.comment,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Branch:
        raw_paths_obj: Any = data.get("paths", [])
        paths: list[list[LadderElement]] = []
        if isinstance(raw_paths_obj, list):
            for raw_path in cast(list[Any], raw_paths_obj):
                if isinstance(raw_path, list):
                    paths.append(
                        [
                            LadderElement.from_dict(cast(dict[str, Any], el))
                            for el in cast(list[Any], raw_path)
                            if isinstance(el, dict)
                        ]
                    )
        return cls(paths=paths, comment=str(data.get("comment", "")))


@dataclass
class EmptyElement(LadderElement):
    type: str = "empty"

    def to_dict(self) -> dict[str, Any]:
        return {"type": "empty"}


@dataclass
class Timer(LadderElement):
    type: str = "timer"
    timer_type: TimerType = TimerType.TON
    instance: str = ""
    preset: str = "T#5S"
    q_operand: OperandRef | None = None
    et_operand: OperandRef | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "type": "timer",
            "timer_type": self.timer_type.value,
            "instance": self.instance,
            "preset": self.preset,
            "comment": self.comment,
        }
        if self.q_operand:
            data["q_operand"] = self.q_operand.name
        if self.et_operand:
            data["et_operand"] = self.et_operand.name
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Timer:
        raw_type = str(data.get("type", "timer"))
        if raw_type == "timer_off_delay":
            timer_type = TimerType.TOF
        elif raw_type == "timer_on_delay":
            timer_type = TimerType.TON
        else:
            timer_type = TimerType(str(data.get("timer_type", "TON")))
        instance = str(data.get("instance") or data.get("timer_instance") or "")
        preset = str(data.get("preset") or data.get("preset_time") or "T#5S")
        return cls(
            timer_type=timer_type,
            instance=instance,
            preset=preset,
            q_operand=OperandRef(name=str(data["q_operand"]))
            if data.get("q_operand")
            else None,
            et_operand=OperandRef(name=str(data["et_operand"]))
            if data.get("et_operand")
            else None,
            comment=str(data.get("comment", "")),
        )


@dataclass
class Counter(LadderElement):
    type: str = "counter"
    counter_type: CounterType = CounterType.CTU
    instance: str = ""
    preset: str = "5"
    q_operand: OperandRef | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "type": "counter",
            "counter_type": self.counter_type.value,
            "instance": self.instance,
            "preset": self.preset,
            "comment": self.comment,
        }
        if self.q_operand:
            data["q_operand"] = self.q_operand.name
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Counter:
        return cls(
            counter_type=CounterType(str(data.get("counter_type", "CTU"))),
            instance=str(data.get("instance", "")),
            preset=str(data.get("preset", "5")),
            q_operand=OperandRef(name=str(data["q_operand"]))
            if data.get("q_operand")
            else None,
            comment=str(data.get("comment", "")),
        )


@dataclass
class Comparator(LadderElement):
    type: str = "EQ"
    op: ComparatorOp = ComparatorOp.EQ
    operand_a: OperandRef = field(default_factory=OperandRef)
    operand_b: OperandRef = field(default_factory=OperandRef)

    def __post_init__(self) -> None:
        self.op = ComparatorOp(self.type)

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": self.op.value,
            "operand_a": self.operand_a.name,
            "operand_b": self.operand_b.name,
            "comment": self.comment,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Comparator:
        op = ComparatorOp(str(data.get("type", "EQ")))
        return cls(
            type=op.value,
            op=op,
            operand_a=OperandRef(name=str(data.get("operand_a", ""))),
            operand_b=OperandRef(name=str(data.get("operand_b", ""))),
            comment=str(data.get("comment", "")),
        )


@dataclass
class MathElement(LadderElement):
    type: str = "ADD"
    op: MathOp = MathOp.ADD
    dest: OperandRef = field(default_factory=OperandRef)
    src_a: OperandRef = field(default_factory=OperandRef)
    src_b: OperandRef | None = None

    def __post_init__(self) -> None:
        self.op = MathOp(self.type)

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "type": self.op.value,
            "dest": self.dest.name,
            "src_a": self.src_a.name,
            "comment": self.comment,
        }
        if self.src_b:
            data["src_b"] = self.src_b.name
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MathElement:
        op = MathOp(str(data.get("type", "ADD")))
        return cls(
            type=op.value,
            op=op,
            dest=OperandRef(name=str(data.get("dest", ""))),
            src_a=OperandRef(name=str(data.get("src_a", ""))),
            src_b=OperandRef(name=str(data["src_b"])) if data.get("src_b") else None,
            comment=str(data.get("comment", "")),
        )


@dataclass
class MoveElement(LadderElement):
    type: str = "move"
    src: OperandRef = field(default_factory=OperandRef)
    dest: OperandRef = field(default_factory=OperandRef)

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": "move",
            "src": self.src.name,
            "dest": self.dest.name,
            "comment": self.comment,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MoveElement:
        return cls(
            src=OperandRef(name=str(data.get("src", ""))),
            dest=OperandRef(name=str(data.get("dest", ""))),
            comment=str(data.get("comment", "")),
        )


@dataclass
class BoxCall(LadderElement):
    type: str = "box"
    box_type: str = ""
    instance: str = ""
    inputs: dict[str, str] = field(default_factory=_empty_str_dict)
    outputs: dict[str, str] = field(default_factory=_empty_str_dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": "box",
            "box_type": self.box_type,
            "instance": self.instance,
            "inputs": dict(self.inputs),
            "outputs": dict(self.outputs),
            "comment": self.comment,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> BoxCall:
        raw_in_obj: Any = data.get("inputs", {})
        raw_out_obj: Any = data.get("outputs", {})
        inputs = (
            {str(k): str(v) for k, v in cast(dict[Any, Any], raw_in_obj).items()}
            if isinstance(raw_in_obj, dict)
            else {}
        )
        outputs = (
            {str(k): str(v) for k, v in cast(dict[Any, Any], raw_out_obj).items()}
            if isinstance(raw_out_obj, dict)
            else {}
        )
        return cls(
            box_type=str(data.get("box_type", "")),
            instance=str(data.get("instance", "")),
            inputs=inputs,
            outputs=outputs,
            comment=str(data.get("comment", "")),
        )


@dataclass
class LadderRung:
    elements: list[LadderElement] = field(default_factory=_empty_elements)

    def to_dict(self) -> list[dict[str, Any]]:
        return [el.to_dict() for el in self.elements]

    @classmethod
    def from_dict(cls, data: list[dict[str, Any]]) -> LadderRung:
        return cls(elements=[LadderElement.from_dict(el) for el in data])


@dataclass
class LadderNetwork:
    index: int = 0
    title: str = ""
    comment: str = ""
    rung: LadderRung = field(default_factory=LadderRung)

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"title": self.title, "comment": self.comment}
        elements = self.rung.to_dict()
        if elements:
            data["elements"] = elements
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any], index: int = 0) -> LadderNetwork:
        raw_elements_obj: Any = data.get("elements", [])
        typed_elements: list[dict[str, Any]] = (
            [
                cast(dict[str, Any], el)
                for el in cast(list[Any], raw_elements_obj)
                if isinstance(el, dict)
            ]
            if isinstance(raw_elements_obj, list)
            else []
        )
        return cls(
            index=index,
            title=str(data.get("title", "")),
            comment=str(data.get("comment", "")),
            rung=LadderRung.from_dict(typed_elements),
        )


@dataclass
class LadderBlock:
    name: str = ""
    number: int = 0
    networks: list[LadderNetwork] = field(default_factory=_empty_networks)
    inputs: list[InterfaceVariable] = field(default_factory=_empty_vars)
    outputs: list[InterfaceVariable] = field(default_factory=_empty_vars)
    inouts: list[InterfaceVariable] = field(default_factory=_empty_vars)
    statics: list[InterfaceVariable] = field(default_factory=_empty_vars)

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "blockName": self.name,
            "blockNumber": self.number,
            "networks": [n.to_dict() for n in self.networks],
        }
        interface: dict[str, Any] = {}
        if self.inputs:
            interface["inputs"] = [v.to_dict() for v in self.inputs]
        if self.outputs:
            interface["outputs"] = [v.to_dict() for v in self.outputs]
        if self.inouts:
            interface["inouts"] = [v.to_dict() for v in self.inouts]
        if self.statics:
            interface["local"] = [v.to_dict() for v in self.statics]
        if interface:
            data["interface"] = interface
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> LadderBlock:
        raw_iface: Any = data.get("interface", {})
        iface: dict[str, Any] = (
            cast(dict[str, Any], raw_iface) if isinstance(raw_iface, dict) else {}
        )
        raw_nets_obj: Any = data.get("networks", [])
        raw_nets = cast(list[Any], raw_nets_obj) if isinstance(raw_nets_obj, list) else []

        def _parse_vars(raw: Any) -> list[InterfaceVariable]:
            if not isinstance(raw, list):
                return []
            return [
                InterfaceVariable.from_dict(cast(dict[str, Any], v))
                for v in cast(list[Any], raw)
                if isinstance(v, dict)
            ]

        statics_raw: Any = iface.get("local") or iface.get("static") or []
        return cls(
            name=str(data.get("blockName", "")),
            number=int(data.get("blockNumber", 0)),
            inputs=_parse_vars(iface.get("inputs", [])),
            outputs=_parse_vars(iface.get("outputs", [])),
            inouts=_parse_vars(iface.get("inouts", [])),
            statics=_parse_vars(statics_raw),
            networks=[
                LadderNetwork.from_dict(cast(dict[str, Any], n), idx)
                for idx, n in enumerate(raw_nets, 1)
                if isinstance(n, dict)
            ],
        )

    def to_json_str(self, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=indent)
