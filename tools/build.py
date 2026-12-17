"""Run with Blender in background mode. No game, add-on, network or user profile required."""

from pathlib import Path
import argparse
import os
import sys
import tempfile
import zipfile

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import bpy
import mesh
from mesh import Digest, Require
from settings import Root, Read, Load, Project
from assets import JsonBytes, Token, ColorTable, TextureInputs, Materials
from dynamics import RuntimeClp, AuditWeights, ApplyClpSettings

def VertexCount(SceneObject):
    return len(SceneObject.data.vertices)

def Export(Actor, Recompute=False, SelfTest=False):
    Name = Token(Actor["id"])
    Base = "source/" + Name + "/"
    Layout = Load(Base + "layout.yaml")

    Require(
        Layout["actor"] == Name and len(Layout["levels"]) == Load("config/acceptance.yaml")["lodCount"],
        Name + " invalid layout",
    )

    Profile = Actor["motion"]
    Blend = Root / Base / (Name + ".blend")
    Require(Blend.resolve(strict=True) == Blend, "Unexpected Blender path")

    if Profile.get("trial"):
        Require(
            Digest(Blend.read_bytes()) == Profile["scene_sha256"],
            "A comparison requires the original M6 scene: " + Name,
        )

    bpy.ops.wm.open_mainfile(filepath=str(Blend), load_ui=False, use_scripts=False)
    Scene = bpy.context.scene
    Scene.frame_set(1)
    bpy.context.view_layer.update()

    Require(
        not bpy.data.libraries and not bpy.utils.blend_paths(absolute=False, packed=False, local=True),
        "Pack all external data before building " + Name,
    )

    for Image in bpy.data.images:

        if Image.packed_file:
            Require(
                Image.filepath_raw.startswith("//")
                and ".." not in Image.filepath_raw.replace(chr(92), "/").split("/"),
                "Absolute or parent image path",
            )

    Armature = Scene.objects[Name]
    mesh.CheckRig(Armature, Layout["rig"])

    Palette = {Bone: Index for Index, Bone in enumerate(Layout["palette"])}
    Require(
        len(Palette) == len(Layout["palette"]) and set(Palette) <= set(Layout["rig"]),
        Name + " invalid bone palette",
    )

    Raw = Read(Base + "model.minfo")
    Require(Digest(Raw) == Layout["metadata_hash"], Name + " metadata mismatch")

    Limits = []
    Output = RuntimeClp(Actor, Layout)

    for Index, Row in enumerate(Layout["levels"]):
        Group = bpy.data.collections[Row["collection"]]
        LevelArguments = (Group, Row, Palette, Armature, Recompute)
        Data, LowerBound, UpperBound = mesh.PackLevel(*LevelArguments)

        Require(len(Data) == Row["vertices"] * 48 + Row["triangles"] * 12, "Stream size mismatch")
        AuditWeights(Data, Row["vertices"], Palette, Actor["motion"])

        Output[f"model_streaming/lod{Index}/{Name}.mmesh"] = Data
        Limits.append((LowerBound, UpperBound))
        print(
            Name,
            Group.name,
            Row["vertices"],
            "vertices",
            Row["triangles"],
            "triangles",
            Digest(Data)[:12],
            flush=True,
        )

        if Index == 0 and SelfTest:
            # Prove the export follows a real vertex edit and can be reversed without saving.
            TestObject = min(Group.objects, key=VertexCount)
            Vertex = TestObject.data.vertices[0]
            Previous = Vertex.co.copy()

            try:
                Vertex.co.x += 0.0001
                TestObject.data.update()
                Altered = mesh.PackLevel(*LevelArguments)[0]
                Require(Altered != Data, "Geometry edit did not reach the model stream")
            finally:
                Vertex.co = Previous
                TestObject.data.update()

            Require(mesh.PackLevel(*LevelArguments)[0] == Data, "Round-trip mismatch")
            print(Name, "in-memory vertex edit and undo verified", flush=True)

    Output["model/pl/" + Name + "/" + Name + ".minfo"] = mesh.Bounds(Raw, Layout, Limits)
    return Output

def WriteArchive(Payload, Config, Hashes, Changed, Profile, IsDev):
    Key = Token(Config["ModId"])
    Version = Token(Config["ModVersion"])
    Suffix = "-dev-" + Digest(JsonBytes(Hashes))[:10] if IsDev else ""
    Variant = "-m6-" + Token(Profile["trial"]) if Profile.get("trial") else ""
    Stem = Key + "-" + Version + Variant + Suffix

    Target = Root / "dist"
    Require(Target.resolve() == Target, "Output directory cannot be a symbolic link")
    Target.mkdir(exist_ok=True)

    with tempfile.TemporaryDirectory(dir=Target) as Scratch:
        TempArchive = Path(Scratch) / str(Stem + ".zip")

        with zipfile.ZipFile(TempArchive, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as Archive:

            for FilePath, Raw in sorted(Payload.items()):
                Item = zipfile.ZipInfo(Key + "/" + FilePath, date_time=(1980, 1, 1, 0, 0, 0))
                Item.create_system = 3
                Item.external_attr = 0o100644 << 16
                Archive.writestr(Item, Raw, compress_type=zipfile.ZIP_DEFLATED, compresslevel=6)

        with zipfile.ZipFile(TempArchive) as Archive:
            Require(
                Archive.namelist() == [Key + "/" + ResourcePath for ResourcePath in sorted(Payload)],
                "Unexpected ZIP entries",
            )

            for FilePath, AssetHash in Hashes.items():
                Require(
                    Digest(Archive.read(Key + "/" + FilePath)) == AssetHash, "ZIP readback failed: " + FilePath
                )

        ArchiveHash = Digest(TempArchive.read_bytes())
        Report = dict(
            file=TempArchive.name,
            sha256=ArchiveHash,
            size=TempArchive.stat().st_size,
            game_files=len(Hashes) - 1,
            motion=Profile,
            changed_from_baseline=Changed,
            hashes=Hashes,
        )
        TempArchive.with_suffix(".json").write_bytes(JsonBytes(Report))
        TempArchive.with_suffix(".sha256").write_text(
            ArchiveHash + "  " + TempArchive.name + "\n", encoding="ascii", newline="\n"
        )

        # Refuse to overwrite different output for the same version.
        for StagedFile in Path(Scratch).iterdir():
            OutputFile = Target / StagedFile.name
            Require(
                OutputFile.resolve() == OutputFile
                and (
                    not OutputFile.exists() or Digest(StagedFile.read_bytes()) == Digest(OutputFile.read_bytes())
                ),
                "Different local artifact exists. Move it aside or change the version: " + str(OutputFile),
            )

        for StagedFile in sorted(Path(Scratch).iterdir()):
            OutputFile = Target / StagedFile.name

            if not OutputFile.exists():
                os.replace(StagedFile, OutputFile)

    print("Verified", TempArchive.name, ArchiveHash, flush=True)

def Assemble(Actor, Colors, Recalculate=False, SelfTest=False):
    Game = Materials(Actor, Colors, TextureInputs(Actor))
    Model = Export(Actor, Recalculate, SelfTest)

    Require(not Game.keys() & Model.keys(), "Duplicate game asset")
    Game.update(Model)

    return {"GBFR/data/" + FilePath: Raw for FilePath, Raw in Game.items()}

def SelectPhysics(Actor, Baseline, Data, Trial=None, SelfTest=False):
    """Release uses the accepted profile. Comparisons lock the same pre-physics M6 models."""

    Key = Actor["id"]
    Selected = Trial or Data["default"]
    Preset = Data["profiles"][Selected]
    Profile = dict(Actor["motion"], profile=Selected, settings=Preset["settings"])
    Clp = f"GBFR/data/pl/{Key}/cloth/{Key}_0_{Profile['physics_group']}_clp.bxm"

    if SelfTest:
        Template = Read(f"source/{Key}/chest.clp.bxm")

        for Label, Case in Data["profiles"].items():
            Require((Label == "control") == (not Case["settings"]), "Invalid CLP control")
            Result = ApplyClpSettings(Template, Case["settings"])
            Require(Digest(Result) == Case["sha256"], Key + " CLP mismatch: " + Label)

        print(Key, "all physics profiles verified", flush=True)

    if Trial:
        Original = Data["m6"]
        Profile.update(trial=Trial, scene_sha256=Original["scene_sha256"])
        Models = {ResourcePath for ResourcePath in Baseline if ResourcePath.endswith((".mmesh", ".minfo"))}
        Require(
            len(Models) == len(Original["models"]) and Models == Original["models"].keys() and Clp in Baseline,
            "Incomplete M6 model reference",
        )
        Baseline = {**Baseline, **Original["models"], Clp: Preset["sha256"]}

    print(Key, "physics", Selected, flush=True)
    return dict(Actor, motion=Profile), Baseline

def Main(CommandLine):
    Parser = argparse.ArgumentParser()
    Mode = Parser.add_mutually_exclusive_group()
    Mode.add_argument("--release", action="store_true", help="Require the accepted baseline and create ZIP")
    Mode.add_argument("--dev", action="store_true", help="Build an isolated content-addressed candidate")
    Parser.add_argument("--self-test", action="store_true", help="Test reversible edits in memory")
    Parser.add_argument("--recalculate", action="store_true", help="Recompute all shading frames")
    Parser.add_argument("--actor", help="Optional identity check for batch calls")

    Physics = Load("config/physics_trials.yaml")
    Parser.add_argument("--physics-trial", choices=tuple(Physics["profiles"]))

    Arguments = Parser.parse_args(CommandLine)

    Actor, Config, Policy = Project()
    Key = Token(Actor["id"])
    Token(Config["ModId"])

    Require(not Arguments.actor or Arguments.actor == Key, "This project belongs to " + Key)
    Require(Config["ModId"].rsplit(".", 1)[-1] == Actor["package"]["character"].casefold(), "Mod ID mismatch")

    print("Blender", bpy.app.version_string, flush=True)
    print("Blender executable", bpy.app.binary_path, flush=True)
    print("Package", Config["ModId"], Config["ModName"], Config["ModDescription"], flush=True)

    Baseline = Load("config/baseline.yaml")
    Actor["motion"]["physics_group"] = Policy["physicsGroup"]
    Actor, Baseline = SelectPhysics(Actor, Baseline, Physics, Arguments.physics_trial, Arguments.self_test)

    Payload = Assemble(Actor, ColorTable(Policy), Arguments.recalculate, Arguments.self_test)

    Require(
        set(Payload) == set(Baseline) and len(Payload) == Policy["gameResources"], Key + " unexpected asset set"
    )
    Require(len({FilePath.casefold() for FilePath in Payload}) == len(Payload), "Overlapping asset paths")

    Hashes = {FilePath: Digest(Data) for FilePath, Data in sorted(Payload.items())}
    Changed = [FilePath for FilePath, Value in Hashes.items() if Value != Baseline[FilePath]]

    if Arguments.physics_trial:
        Require(not Changed, "Only the selected physics profile may differ from M6: " + str(Changed))

    print(Key, "verified", len(Hashes), "game resources,", len(Changed), "changed:", Changed, flush=True)
    Require(not Changed or not Arguments.release, "Release differs from the reference. Use --dev to test edits.")

    Payload["ModConfig.json"] = JsonBytes(Config)
    Hashes["ModConfig.json"] = Digest(Payload["ModConfig.json"])

    if Arguments.dev or Arguments.release:
        WriteArchive(Payload, Config, Hashes, Changed, Actor["motion"], Arguments.dev)
    else:
        print("Dry run finished. No outputs written.")

# Import compatibility only. All internal calls use the current API.
if __name__ != "__main__":

    if __package__:
        from .gbfr_compat import RegisterLegacy
    else:
        from gbfr_compat import RegisterLegacy

    RegisterLegacy(
        globals(),
        {
            "export": (Export, "actor recalc self_test"),
            "write_archive": (WriteArchive, "payload config hashes changed profile dev"),
            "assemble": (Assemble, "actor colors recalculate self_test"),
            "select_physics": (SelectPhysics, "actor baseline data trial self_test"),
            "main": (Main, "argv"),
        },
    )

if __name__ == "__main__":
    Main(sys.argv[sys.argv.index("--") + 1 :])
