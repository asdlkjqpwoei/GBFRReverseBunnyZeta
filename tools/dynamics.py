"""Native GBFR chest physics on the original ReverseBunny skin weights."""

import math
import struct

import numpy as np

from assets import Read, Token
from mesh import Digest, Require

def InspectClp(Raw, References=None):
    """Read the native XML/BXM string table. Return value offsets, not text search hits."""

    Require(Raw[:4] == b"XML\0", "Invalid CLP magic")
    Count, Entries, Size = struct.unpack_from(">HHI", Raw, 8)
    Data = 16 + 8 * Count
    Strings = Data + 4 * Entries

    Require(Strings + Size == len(Raw), "Invalid CLP size")

    def Node(NodeIndex):
        Require(0 <= NodeIndex < Count, "Invalid CLP node")
        Length, First, Attributes, Slot = struct.unpack_from(">4H", Raw, 16 + NodeIndex * 8)
        Require(not Attributes and Slot < Entries and First + Length <= Count, "Invalid CLP tree")

        Key, StringPosition = struct.unpack_from(">HH", Raw, Data + 4 * Slot)

        def String(Offset):
            Require(Offset < Size, "Invalid CLP string reference")
            Start = Strings + Offset
            return Raw[Start : Raw.index(b"\0", Start)].decode("ascii")

        return (
            String(Key),
            (String(StringPosition) if StringPosition != 65535 else ""),
            Strings + StringPosition,
            range(First, First + Length),
            Data + 4 * Slot + 2,
        )

    Name, _, _, Sections, _ = Node(0)
    Table = {Node(NodeIndex)[0]: Node(NodeIndex) for NodeIndex in Sections}

    Require(Name == "CLOTH" and Table["CLOTH_WK_NUM"][1] == "4", "Expected two chest chains")

    def Fields(Row):
        Children = [Node(NodeIndex) for NodeIndex in Row[3]]
        Result = {NodeData[0]: NodeData[1:3] for NodeData in Children}
        Require(len(Result) == len(Children), "Duplicate CLP key")

        if References is not None:
            References.append({NodeData[0]: NodeData[4] for NodeData in Children})

        return Result

    Header = Fields(Table["CLOTH_HEADER"])
    Rows = [Fields(Node(NodeIndex)) for NodeIndex in Table["CLOTH_WK_LIST"][3]]

    Require(
        Header["id_"][0] == "7" and Header["bChestParamAvailable_"][0] == "1" and len(Rows) == 4,
        "Wrong CLP group",
    )
    return Header, Rows

def ApplyClpSettings(Raw, Settings):
    """Apply numeric values to the native two chains. Never import donor joints."""

    if not Settings:
        return Raw

    Allowed = {
        "airResistance_",
        "localGravityRate_",
        "localGravityBlendFlg_",
        "localGravityBlendRate_",
        "moveSpdRate_",
    }
    Values = Settings["header"]
    NodeValues = Settings["joint"]

    Require(
        set(Values) == Allowed and set(NodeValues) == {"rotLimit", "weight_"}, "Unexpected physics trial keys"
    )

    References = []
    Header, Rows = InspectClp(Raw, References)

    Require(
        Allowed <= Header.keys()
        and Header["localGravityType_"][0] == "2"
        and Header["airResistance4Chest_"][0] == "0.980000"
        and all(Row["offset"][0].split()[0] == "0.100000" for Row in Rows),
        "Unexpected chest profile",
    )

    def FieldText(Fields):
        return [{FieldKey: Item[0] for FieldKey, Item in Part.items()} for Part in Fields]

    Expected = FieldText([Header, *Rows])
    Patch = bytearray(Raw)
    Size = struct.unpack_from(">I", Raw, 12)[0]
    Start = len(Raw) - Size

    # Many fields share "0", "0.000000" or "1.000000". Only move the
    # selected field's reference to an existing or newly appended string.
    def SetValue(Index, Key, Value):
        Expected[Index][Key] = Value
        Word = Value.encode("ascii") + b"\0"
        StringPosition = Patch.find(b"\0" + Word, Start) + 1

        if StringPosition == 0:
            StringPosition = len(Patch)
            Patch.extend(Word)

        Require(StringPosition - Start < 65535, "CLP reference overflow")
        struct.pack_into(">H", Patch, References[Index][Key], StringPosition - Start)

    for Key in sorted(Values):
        SettingValue = Values[Key]
        Require(type(SettingValue) in (int, float) and 0 <= SettingValue <= 1, "Invalid trial value: " + Key)

        if Key == "localGravityBlendFlg_":
            Require(SettingValue in (0, 1), "Invalid gravity blend switch")
            SetValue(0, Key, str(int(SettingValue)))
        else:
            SetValue(0, Key, f"{SettingValue:.6f}")

    Require(
        0 < NodeValues["rotLimit"] <= math.pi / 4
        and math.isfinite(NodeValues["weight_"])
        and NodeValues["weight_"] > 0,
        "Unexpected reference node parameters",
    )

    for JointIndex in range(1, len(References)):

        for Key in sorted(NodeValues):
            SetValue(JointIndex, Key, f"{NodeValues[Key]:.6f}")

    struct.pack_into(">I", Patch, 12, len(Patch) - Start)
    Result = bytes(Patch)

    Check, CheckRows = InspectClp(Result)
    Require(FieldText([Check, *CheckRows]) == Expected, "Unintended CLP data change")

    return Result

def RuntimeClp(Actor, Layout):
    Key = Token(Actor["id"])
    Profile = Actor["motion"]
    Original = Read(f"source/{Key}/chest.clp.bxm")

    Require(Digest(Original) == Profile["template_sha256"], Key + " wrong motion template")
    Header, Rows = InspectClp(Original)

    Drivers = Profile["drivers"]
    DriverIds = [int(BoneNumber[1:], 16) for BoneNumber in Drivers]

    Require(
        len(set(DriverIds)) == 2
        and [int(Row["no"][0]) for Row in Rows]
        == [BoneNumber for ChainIndex in DriverIds for BoneNumber in (ChainIndex, ChainIndex + 1)],
        "Wrong driver IDs",
    )

    for ChainIndex, Driver in enumerate(Drivers):
        TipBone = "_%03x" % (DriverIds[ChainIndex] + 1)
        Require(
            Driver in Layout["palette"]
            and Layout["rig"][TipBone][0] == Driver
            and int(Rows[2 * ChainIndex]["noDown"][0]) == DriverIds[ChainIndex] + 1
            and int(Rows[2 * ChainIndex + 1]["noUp"][0]) == DriverIds[ChainIndex],
            Key + " invalid native chest chain",
        )

    Patched = ApplyClpSettings(Original, Profile["settings"])
    return {f"pl/{Key}/cloth/{Key}_0_{Profile['physics_group']}_clp.bxm": Patched}

def AuditWeights(Stream, VertexCount, Palette, Profile):
    """Check the actual packed influence stream, including both sides, at every LOD."""

    DriverIds = np.frombuffer(Stream, "<u2", 4 * VertexCount, 32 * VertexCount).reshape(-1, 4)
    Weights = np.frombuffer(Stream, "<u2", 4 * VertexCount, 40 * VertexCount).reshape(-1, 4)
    MaximumWeight = Profile["base_peak"]

    for Name in Profile["drivers"]:
        Values = Weights[DriverIds == Palette[Name]]
        Require(
            Values.size and int(Values.max()) == MaximumWeight,
            f"{Name}: expected a painted peak of {MaximumWeight}/65535. Check weights and motion profile.",
        )

# Import compatibility only. All internal calls use the current API.
if __name__ != "__main__":

    if __package__:
        from .gbfr_compat import RegisterLegacy
    else:
        from gbfr_compat import RegisterLegacy

    RegisterLegacy(
        globals(),
        {
            "inspect_clp": (InspectClp, "raw refs"),
            "apply_clp_settings": (ApplyClpSettings, "raw settings"),
            "runtime_clp": (RuntimeClp, "actor layout"),
            "audit_weights": (AuditWeights, "stream vertex_count palette profile"),
        },
    )
