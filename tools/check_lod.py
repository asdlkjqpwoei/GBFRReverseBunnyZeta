"""Read-only audit of GBFR mesh redirects. Uses only the Python standard library."""

import argparse
import os
from pathlib import Path
import re
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from settings import Project

GameLogPattern = "*granblue_fantasy_relink.txt"
ManagerPrefix = "[gbfrelink.utility.manager] "
MeshPattern = re.compile(r"(?:^|/)([^/]+)/gbfr/data/model_streaming/lod([0-3])/(pl\d+)\.mmesh$")

def Audit(Lines, Actors):
    """Separate target package paths from other mods using the same filenames."""

    Events = {ActorRecord["id"]: {"added": [], "hits": [[], [], [], []], "other": {}} for ActorRecord in Actors}
    Packages = {ActorRecord["id"]: ActorRecord["package"]["id"].lower() for ActorRecord in Actors}
    Redirects = 0

    for LineNumber, Raw in enumerate(Lines, 1):
        _, Found, Message = Raw.strip().lower().replace("\\", "/").partition(ManagerPrefix)

        if not Found:
            continue

        if Message.startswith("redirect: "):
            Redirects += 1
            Match = MeshPattern.search(Message.removeprefix("redirect: ").strip('"'))

            if not Match:
                continue

            Package, LodIndex, Actor = Match.groups()

            if Actor not in Events:
                continue

            if Package == Packages[Actor]:
                Events[Actor]["hits"][int(LodIndex)].append(LineNumber)
            elif LodIndex == "2":
                Events[Actor]["other"].setdefault(Package, []).append(LineNumber)
        elif ": added " in Message:

            for Actor, Package in Packages.items():
                Target = f"model_streaming/lod2/{Actor}.mmesh"

                if Message == f"- {Package}: added {Target} as new external file":
                    Events[Actor]["added"].append(LineNumber)

    return Redirects, Events

def LogOrder(Candidate):
    return Candidate.stat().st_mtime_ns, Candidate.name

def Main(CommandLine):
    Parser = argparse.ArgumentParser(description=__doc__)
    Parser.add_argument("path", nargs="?", type=Path, help="Log file or directory (default: Reloaded-II logs)")
    Parser.add_argument("--all", action="store_true", help="Report all GBFR sessions separately")
    Arguments = Parser.parse_args(CommandLine)

    FilePath = Arguments.path

    if FilePath is None:

        if not os.environ.get("APPDATA"):
            Parser.error("Please supply a Reloaded-II log file or directory.")

        FilePath = Path(os.environ["APPDATA"]) / "Reloaded-Mod-Loader-II" / "Logs"

    if FilePath.is_file():
        Files = [FilePath]
    else:
        Files = sorted((LogPath for LogPath in FilePath.glob(GameLogPattern) if LogPath.is_file()), key=LogOrder)

    if not Files:
        Parser.error("No GBFR logs found.")

    Actor, Manifest, _ = Project()
    Actors = [{"id": Actor["id"], "package": {"id": Manifest["ModId"]}}]

    print("Per session: current package IDs only. Redirect counts do not prove a read or a draw.")

    for File in Files if Arguments.all else Files[-1:]:
        with File.open(encoding="utf-8-sig", errors="replace") as Handle:
            Total, Events = Audit(Handle, Actors)
        print(f"\n{File.name}   manager redirects={Total}")

        for Actor, Event in Events.items():
            Hits = Event["hits"]
            Status = "ROUTED" if Hits[2] else "NO TRACE" if not Total else "NOT OBSERVED"
            print(
                f"  {Actor}  LOD2 Added lines={Event['added']}  "
                f"LOD0/1/2/3={list(map(len, Hits))}  LOD2 {Status} lines={Hits[2]}"
            )

            for Package, Lines in Event["other"].items():
                print(f"    excluded LOD2 {Package} lines={Lines}")

# Import compatibility only. All internal calls use the current API.
if __name__ != "__main__":

    if __package__:
        from .gbfr_compat import RegisterLegacy
    else:
        from gbfr_compat import RegisterLegacy

    RegisterLegacy(
        globals(),
        {
            "GAME_LOG": GameLogPattern,
            "MANAGER": ManagerPrefix,
            "MESH": MeshPattern,
            "audit": (Audit, "lines actors"),
            "main": (Main, "argv"),
        },
    )

if __name__ == "__main__":
    # Blender passes the script's own options after "--".
    Main(sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else sys.argv[1:])
