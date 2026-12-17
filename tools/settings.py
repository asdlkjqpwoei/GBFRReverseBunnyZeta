"""Resource checks and UTF-8 configuration shared by Blender and the offline tools."""

import json
from pathlib import Path
import sys

sys.dont_write_bytecode = True
Root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Root / "tools/vendor"))
import yaml

class SettingsLoader(yaml.SafeLoader):

    def construct_mapping(self, node, deep=False):
        Value = super().construct_mapping(node, deep)

        if len(Value) != len(node.value):
            raise ValueError(f"Duplicate YAML key near line {node.start_mark.line + 1}")

        return Value

def Unique(Pairs):
    Result = dict(Pairs)

    if len(Result) != len(Pairs):
        raise ValueError("Duplicate JSON key")

    return Result

def Read(FilePath):
    Source = Root / FilePath

    if not Source.is_relative_to(Root) or Source.resolve(strict=True) != Source or not Source.is_file():
        raise ValueError(f"Invalid project path {FilePath}")

    return Source.read_bytes()

def Load(FilePath):
    Raw = Read(FilePath).decode("utf-8")

    if Raw.startswith("\ufeff"):
        raise ValueError(f"Unexpected BOM in {FilePath}")

    if str(FilePath).endswith(".yaml"):
        return yaml.load(Raw, Loader=SettingsLoader)

    if str(FilePath).endswith(".json"):
        return json.loads(Raw, object_pairs_hook=Unique)

    raise ValueError(f"Unsupported configuration {FilePath}")

def Project():
    Actor = Load("config/actor.yaml")
    Manifest = Load("config/ModConfig.json")
    Policy = Load("config/acceptance.yaml")

    Name = Actor["package"]["character"]

    if Manifest["ModName"] != Policy["namePrefix"] + Name or any(
        Character.isspace() for Character in Manifest["ModName"]
    ):
        raise ValueError("Unexpected ModName")

    if Manifest["ModDescription"] != Policy["descriptionPrefix"] + " " + Name:
        raise ValueError("Unexpected ModDescription")

    if Manifest.get("ModDll") or Manifest.get("IsLibrary") or len(Manifest["ModDependencies"]) != 1:
        raise ValueError("Data-only configuration required")

    return Actor, Manifest, Policy

# Import compatibility only. All internal calls use the current API.
if __name__ != "__main__":

    if __package__:
        from .gbfr_compat import RegisterLegacy
    else:
        from gbfr_compat import RegisterLegacy

    RegisterLegacy(
        globals(),
        {
            "ROOT": Root,
            "unique": (Unique, "pairs"),
            "read": (Read, "path"),
            "load": (Load, "path"),
            "project": (Project, ""),
        },
    )
