"""Read lossless material inputs and turn the working DDS files into game containers."""

import json
import re
import struct
from settings import Read, Load
from mesh import Digest, Require

def JsonBytes(Item):
    return (json.dumps(Item, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")

def Token(Value):
    Require(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]*", Value), f"Invalid asset ID: {Value}")
    return Value

def InspectMaterial(Blob, Positions=None):
    """Walk the MMAT FlatBuffer without an add-on or code generator."""

    def Number(Format, Offset):
        Require(Offset >= 0, "Negative MMAT address")
        return struct.unpack_from("<" + Format, Blob, Offset)[0]

    def Field(Base, Index):
        VTable = Base - Number("i", Base)
        Offset = 4 + 2 * Index

        Require(VTable >= 0 and Offset + 2 <= Number("H", VTable), "Missing table entry")
        Delta = Number("H", VTable + Offset)
        Require(Delta > 0, "Missing material field")

        return Base + Delta

    def ReadTarget(Offset):
        return Offset + Number("I", Offset)

    def Tables(Base, Index):
        StringOffset = ReadTarget(Field(Base, Index))
        Length = Number("I", StringOffset)
        Require(0 < Length <= 128, "Invalid material list")
        return [ReadTarget(StringOffset + 4 * (SlotKey + 1)) for SlotKey in range(Length)]

    RootTable = ReadTarget(0)
    Require(Number("I", Field(RootTable, 0)) == 20230727, "Unsupported material format")

    MaterialSlots = []

    for MaterialOffset in Tables(RootTable, 1):
        Maps = {}

        for Link in Tables(MaterialOffset, 1):
            TextureSlot = Number("I", Field(Link, 0))
            StringOffset = ReadTarget(Field(Link, 1))
            End = StringOffset + 4 + Number("I", StringOffset)

            Require(StringOffset + 4 <= End < len(Blob) and Blob[End] == 0, "Unterminated material name")
            Require(TextureSlot not in Maps, "Duplicate MMAT texture slot")

            Maps[TextureSlot] = Blob[StringOffset + 4 : End].decode("utf8")

            if Positions is not None:
                Positions.append((StringOffset + 4, End, Maps[TextureSlot]))

        MaterialSlots.append(Maps)

    return MaterialSlots

def ColorTable(Policy):
    Colors = Load("config/colors.yaml")

    Require(
        set(Colors) == {str(SlotIndex) for SlotIndex in range(Policy["materials"])},
        "Expected base and ten game colors",
    )
    Require(
        [SlotKey for SlotKey, TextureReference in Colors.items() if TextureReference == "white"]
        == [Policy["whiteColor"]]
        and set(Colors.values()) == {"black", "white"},
        "Incorrect color mapping",
    )

    return Colors

def TextureInputs(Actor):
    Output = {}
    Index = Load("formats/textures.yaml")
    Policy = Load("config/acceptance.yaml")
    Tiers = Policy["textureTiers"]

    for Name, Entry in Index.items():
        Tier, Base = Name.split("/")
        Require(Base.startswith(("rb", Actor["id"] + "_rb")), Name + " belongs to another project")
        Require(Tier in Tiers, "Unknown tier")
        Token(Base)

        Wrapper = Read("formats/wtb/" + Name + ".bin")
        DdsData = Read("textures/" + Name + ".dds")

        Require(Digest(Wrapper) == Entry["header"] and Wrapper[:4] == b"WTB\0", Name + " wrapper mismatch")
        Require(struct.unpack_from("<I", Wrapper, 32)[0] == len(Wrapper) == 4096, Name + " bad DDS offset")
        Require(
            struct.unpack_from("<I", Wrapper, 64)[0] == len(DdsData) == Entry["bytes"], Name + " changed DDS size"
        )

        Header = 148 if DdsData[84:88] == b"DX10" else 128
        Require(
            DdsData[:4] == b"DDS " and Digest(DdsData[:Header]) == Entry["dds_header"],
            Name + " DDS header or mip layout changed",
        )

        Output["texture/" + Name + ".texture"] = Wrapper + DdsData + bytes((-len(DdsData)) % 4096)

    for Tier in Tiers:
        Require(
            sum(Name.startswith("texture/" + Tier + "/") for Name in Output) == Policy["texturesPerTier"],
            "Unexpected texture count",
        )

    return Output

def ScopedName(Actor, ReferenceName):

    if not ReferenceName.startswith("rb"):
        return ReferenceName

    Prefix = Actor["package"]["texture_prefix"]
    Require(re.fullmatch("[a-z]{2}", Prefix) and Prefix != "rb", "Use a unique two-letter texture prefix")

    return Prefix + ReferenceName[2:]

def Materials(Actor, Colors, Inputs):
    """Build a self-contained namespace. Only touch MMAT string bytes at verified offsets."""

    Output = {}
    Used = set()
    Tiers = Load("config/acceptance.yaml")["textureTiers"]
    ActorId = Token(Actor["id"])

    for Index, Theme in Colors.items():
        Raw = Read(f"source/{ActorId}/materials/{Theme}/{Index}.mmat")
        Positions = []
        Slots = InspectMaterial(Raw, Positions)

        for SlotNumber, Name in Actor["albedo"][Theme].items():
            Require(
                Slots[int(SlotNumber)].get(0x3F2B4D59) == Name,
                f"{ActorId} color {Index} slot {SlotNumber} does not match {Theme}",
            )

        Updated = bytearray(Raw)

        for Start, End, ReferenceName in Positions:

            if not ReferenceName.startswith(("rb", ActorId + "_rb")):
                Require(not re.match(r"pl[0-9]+_rb", ReferenceName), "Material depends on another character")
                continue

            Scoped = ScopedName(Actor, ReferenceName)
            Encoded = Scoped.encode("ascii")
            Require(End - Start == len(Encoded), "Texture name changed width")
            Updated[Start:End] = Encoded

            for Tier in Tiers:
                SourceKey = f"texture/{Tier}/{ReferenceName}.texture"
                DestinationKey = f"texture/{Tier}/{Scoped}.texture"

                Require(SourceKey in Inputs, "Missing texture " + ReferenceName)
                Require(
                    DestinationKey not in Output or Inputs[SourceKey] == Output[DestinationKey],
                    "Texture collision",
                )

                Used.add(SourceKey)
                Output[DestinationKey] = Inputs[SourceKey]

        Expected = [
            {MapKey: ScopedName(Actor, TextureName) for MapKey, TextureName in Row.items()} for Row in Slots
        ]
        Require(
            len(Updated) == len(Raw) and InspectMaterial(bytes(Updated)) == Expected,
            f"{ActorId} color {Index}: incorrect texture routing",
        )

        Output[f"model/pl/{ActorId}/vars/{Index}.mmat"] = bytes(Updated)

    Require(Used == set(Inputs), "Unreferenced texture inputs")

    return Output

# Import compatibility only. All internal calls use the current API.
if __name__ != "__main__":

    if __package__:
        from .gbfr_compat import RegisterLegacy
    else:
        from gbfr_compat import RegisterLegacy

    RegisterLegacy(
        globals(),
        {
            "json_bytes": (JsonBytes, "item"),
            "token": (Token, "value"),
            "inspect_material": (InspectMaterial, "blob positions"),
            "color_table": (ColorTable, "policy"),
            "texture_inputs": (TextureInputs, "actor"),
            "scoped_name": (ScopedName, "actor ref"),
            "materials": (Materials, "actor colors inputs"),
        },
    )
