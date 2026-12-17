"""Export the four editable bind-space meshes using Blender's bundled NumPy."""

import hashlib
import struct
import numpy as np

VertexFormat = np.dtype(
    [("p", "<f4", 3), ("n", "<f2", 3), ("pad", "<u2"), ("t", "<f2", 3), ("s", "<f2"), ("uv", "<f2", 2)]
)

def Require(Test, Label):

    if not Test:
        raise ValueError(Label)

def Digest(Data):
    return hashlib.sha256(Data).hexdigest()

def ReadArray(Collection, Key, Width=1, DataType="<i4"):
    Values = np.empty(len(Collection) * Width, dtype=DataType)
    Collection.foreach_get(Key, Values)
    return Values if Width == 1 else Values.reshape(-1, Width)

def ToGameCoordinates(Points):
    Output = Points[:, [0, 2, 1]].copy()
    Output[:, 2] *= -1
    return Output

def ReadAttribute(Mesh, Key, Domain="POINT", Width=1):
    Item = Mesh.attributes.get(Key)
    Require(Item is not None and Item.domain == Domain, Mesh.name + " missing " + Key)
    return ReadArray(Item.data, "vector", Width, "<f4") if Width > 1 else ReadArray(Item.data, "value")

def Geometry(Mesh):
    LoopIndices = ReadArray(Mesh.loops, "vertex_index")
    Positions = ToGameCoordinates(ReadArray(Mesh.vertices, "co", 3, "<f4"))
    Layer = Mesh.uv_layers.get("UV0")

    Require(
        Layer and np.all(ReadArray(Mesh.polygons, "loop_total") == 3),
        Mesh.name + " requires triangular faces and UV0",
    )

    Raw = ReadArray(Layer.data, "uv", 2, "<f4")

    Require(
        np.isfinite(Raw).all() and (np.abs(Raw) < 2).all() and np.isfinite(Positions).all(),
        Mesh.name + " invalid UV or position",
    )

    Uv = np.empty((len(Positions), 2), "<f2")
    Uv[LoopIndices] = Raw

    Require(np.array_equal(Uv[LoopIndices], Raw.astype("<f2")), Mesh.name + " split UV on shared vertex")
    return LoopIndices, Positions, Uv

def GeometryHash(Positions, Uv):
    return Digest(Positions.tobytes() + Uv.tobytes())

def SurfaceHash(Mesh):
    Signature = "\n".join(Material.name for Material in Mesh.materials).encode("utf8")
    return Digest(Signature + ReadArray(Mesh.polygons, "material_index").tobytes())

def RigLayout(Armature):
    return {
        Bone.name: [
            Bone.parent.name if Bone.parent else "",
            [float(Component) for Row in Bone.matrix_local for Component in Row],
        ]
        for Bone in Armature.data.bones
    }

def CheckRig(Armature, Reference):
    Actual = RigLayout(Armature)
    Require(Actual.keys() == Reference.keys(), "Armature bone names differ")

    for Key, (Parent, Matrix) in Actual.items():
        Base = Reference[Key]
        Require(
            Base[0] == Parent and np.allclose(Base[1], Matrix, rtol=0, atol=1e-5), "Rest bone changed: " + Key
        )

def Shading(Mesh, LoopIndices, Recompute):
    Normals = ReadAttribute(Mesh, "rb_normal", Width=3).astype(float)
    Tangents = ReadAttribute(Mesh, "rb_tangent", Width=3).astype(float)
    Sign = ReadAttribute(Mesh, "rb_hand")

    if Recompute:

        def PoolByVertex(Values):
            Result = np.zeros((len(Normals), Values.shape[1]), float)
            np.add.at(Result, LoopIndices, Values)
            return Result

        def Normalize(Values, Fallback):
            Length = np.linalg.norm(Values, axis=1, keepdims=True)
            return np.where(Length > 1e-6, Values / np.maximum(1e-6, Length), Fallback)

        def Orthogonalize(Values):
            return Values - (Values * Normals).sum(1, keepdims=True) * Normals

        Mesh.calc_tangents(uvmap="UV0")
        try:
            Normals = Normalize(
                PoolByVertex(ToGameCoordinates(ReadArray(Mesh.corner_normals, "vector", 3, "<f4"))), Normals
            )
            Fallback = Normalize(Orthogonalize(Tangents), Tangents)
            Tangents = Normalize(
                Orthogonalize(PoolByVertex(ToGameCoordinates(ReadArray(Mesh.loops, "tangent", 3, "<f4")))),
                Fallback,
            )
            AccumulatedSigns = np.sign(
                PoolByVertex(ReadArray(Mesh.loops, "bitangent_sign", 1, "<f4")[:, None])[:, 0]
            )
            Sign = np.where(AccumulatedSigns == 0, Sign, AccumulatedSigns)
        finally:
            Mesh.free_tangents()

    Require(np.all(np.abs(Sign) == 1), Mesh.name + " invalid tangent sign")
    return Normals, Tangents, Sign

def Weights(MeshObject, Palette):
    Mesh = MeshObject.data
    LowBits = ReadAttribute(Mesh, "rb_order01")
    HighBits = ReadAttribute(Mesh, "rb_order23")
    BoneIds = np.stack([LowBits & 65535, LowBits >> 16, HighBits & 65535, HighBits >> 16], axis=1).astype("<u2")
    Result = np.zeros(BoneIds.shape, "<u2")

    Indices = {
        VertexGroup.index: Palette[VertexGroup.name]
        for VertexGroup in MeshObject.vertex_groups
        if VertexGroup.name in Palette
    }

    def InfluenceOrder(BoneIndex):
        return -Influences[BoneIndex], BoneIndex

    for VertexIndex, Vertex in enumerate(Mesh.vertices):
        Influences = {
            Indices[GroupWeight.group]: GroupWeight.weight
            for GroupWeight in Vertex.groups
            if GroupWeight.weight > 0 and GroupWeight.group in Indices
        }

        if (
            any(GroupWeight.weight > 0 and GroupWeight.group not in Indices for GroupWeight in Vertex.groups)
            or not 1 <= len(Influences) <= 4
        ):
            raise ValueError(f"{MeshObject.name} vertex {VertexIndex} needs 1-4 palette weights")

        Total = sum(Influences.values())
        Require(0.999 <= Total <= 1.001, f"{MeshObject.name} vertex {VertexIndex} needs normalized weights")

        Order = BoneIds[VertexIndex, : len(Influences)].tolist()

        if set(Order) != Influences.keys():
            Order = sorted(Influences, key=InfluenceOrder)
            BoneIds[VertexIndex] = Order + [0] * (4 - len(Order))

        Row = [round(65535 * Influences[BoneIndex] / Total) for BoneIndex in Order]
        Row[Row.index(max(Row))] += 65535 - sum(Row)
        Require(min(Row) > 0, f"{MeshObject.name} vertex {VertexIndex} weight below export precision")

        Result[VertexIndex, : len(Row)] = Row

    return BoneIds, Result

def PackLevel(Group, Layout, Palette, Armature, Refresh=False):
    VertexCount, FaceCount = Layout["vertices"], Layout["triangles"]
    Vertices = np.zeros(VertexCount, VertexFormat)
    BoneIds = np.zeros((VertexCount, 4), "<u2")
    PackedWeights = np.zeros_like(BoneIds)
    Triangles = np.empty((FaceCount, 3), "<u4")
    Covered = np.zeros(VertexCount, bool)
    Written = np.zeros(FaceCount, bool)

    Require(set(Group.objects.keys()) == set(Layout["objects"]), Group.name + " changed object list")

    for Name, Row in Layout["objects"].items():
        MeshObject = Group.objects[Name]
        ObjectMesh = MeshObject.data

        Require(
            MeshObject.type == "MESH"
            and MeshObject.find_armature() == Armature
            and len(MeshObject.modifiers) == 1
            and not ObjectMesh.shape_keys,
            Name + " requires a single armature modifier and no shape keys",
        )
        Require(
            np.allclose(np.array(MeshObject.matrix_basis), Row["basis"], atol=1e-6),
            Name + " transform changed, edit vertices in Edit Mode",
        )
        Require(SurfaceHash(ObjectMesh) == Row["material_hash"], Name + " changed polygon material assignments")

        VertexIndices = ReadAttribute(ObjectMesh, "rb_index")
        Face = ReadAttribute(ObjectMesh, "rb_triangle", "FACE")

        for Indices, Seen in [(VertexIndices, Covered), (Face, Written)]:
            Require(
                Indices.min() >= 0
                and Indices.max() < len(Seen)
                and len(np.unique(Indices)) == len(Indices)
                and not Seen[Indices].any(),
                Name + " duplicated or out-of-range export IDs",
            )
            Seen[Indices] = True

        LoopIndices, Positions, Uv = Geometry(ObjectMesh)
        Vertices["p"][VertexIndices] = Positions
        Vertices["uv"][VertexIndices] = Uv

        Changed = GeometryHash(Positions, Uv) != Row["geometry_hash"]
        Normals, Tangents, Signs = Shading(ObjectMesh, LoopIndices, Refresh or Changed)
        Vertices["n"][VertexIndices], Vertices["t"][VertexIndices], Vertices["s"][VertexIndices] = (
            Normals,
            Tangents,
            Signs,
        )

        BoneIds[VertexIndices], PackedWeights[VertexIndices] = Weights(MeshObject, Palette)
        Triangles[Face] = VertexIndices[LoopIndices].reshape(-1, 3)[:, ::-1]

    Require(
        Covered.all() and Written.all() and Digest(Triangles.tobytes()) == Layout["index_hash"],
        Group.name + " topology changed",
    )
    Require(
        BoneIds.max() < len(Palette) and (PackedWeights.sum(1) == 65535).all(), Group.name + " invalid skinning"
    )

    Normals, Tangents = Vertices["n"].astype(float), Vertices["t"].astype(float)
    Require(
        np.max(abs((Normals * Tangents).sum(1))) < 0.0015
        and all(np.max(abs(np.linalg.norm(Vector, axis=1) - 1)) < 0.001 for Vector in (Normals, Tangents)),
        Group.name + " bad normal or tangent",
    )

    Positions = Vertices["p"].astype(float)
    PointA, PointB, PointC = Positions[Triangles].transpose(1, 0, 2)
    Require(
        np.all(np.linalg.norm(np.cross(PointB - PointA, PointC - PointA), axis=1) > 0),
        Group.name + " collapsed triangle",
    )

    Uv = Vertices["uv"].astype(float)
    UvA, UvB, UvC = Uv[Triangles].transpose(1, 0, 2)
    ZeroAreaFaces = np.flatnonzero(
        (UvB[:, 0] - UvA[:, 0]) * (UvC[:, 1] - UvA[:, 1]) == (UvB[:, 1] - UvA[:, 1]) * (UvC[:, 0] - UvA[:, 0])
    )
    Require(set(ZeroAreaFaces.tolist()).issubset(Layout["flat_uv"]), Group.name + " new zero-area UV")

    return (
        Vertices.tobytes() + BoneIds.tobytes() + PackedWeights.tobytes() + Triangles.tobytes(),
        Positions.min(0),
        Positions.max(0),
    )

def Bounds(Template, Layout, AllBounds):
    Buffer = bytearray(Template)
    BoxOffset = Layout["box"]
    SphereOffset = Layout["sphere"]
    Box = np.array(struct.unpack_from("<6f", Buffer, BoxOffset)).reshape(2, 3)
    LowerBound, UpperBound = Box
    Center = np.array(struct.unpack_from("<4f", Buffer, SphereOffset))

    Lower = np.min([Item[0] for Item in AllBounds], 0)
    Upper = np.max([Item[1] for Item in AllBounds], 0)

    if np.any(Lower < LowerBound) or np.any(Upper > UpperBound):
        LowerBound = np.minimum(LowerBound, Lower - 1e-5)
        UpperBound = np.maximum(UpperBound, Upper + 1e-5)
        Radius = max(
            Center[3],
            np.linalg.norm(np.maximum(abs(LowerBound - Center[:3]), abs(UpperBound - Center[:3]))) + 1e-5,
        )
        struct.pack_into("<6f", Buffer, BoxOffset, *LowerBound, *UpperBound)
        struct.pack_into("<f", Buffer, SphereOffset + 12, Radius)

    return bytes(Buffer)

# Import compatibility only. All internal calls use the current API.
if __name__ != "__main__":

    if __package__:
        from .gbfr_compat import RegisterLegacy
    else:
        from gbfr_compat import RegisterLegacy

    RegisterLegacy(
        globals(),
        {
            "VERTEX": VertexFormat,
            "require": (Require, "test label"),
            "digest": (Digest, "data"),
            "array": (ReadArray, "collection key width dtype"),
            "xyz": (ToGameCoordinates, "points"),
            "attribute": (ReadAttribute, "mesh key domain width"),
            "geometry": (Geometry, "mesh"),
            "geo_hash": (GeometryHash, "p uv"),
            "surface_hash": (SurfaceHash, "mesh"),
            "rig_layout": (RigLayout, "arm"),
            "check_rig": (CheckRig, "arm reference"),
            "shading": (Shading, "mesh local recompute"),
            "weights": (Weights, "ob palette"),
            "pack_level": (PackLevel, "group layout palette arm refresh"),
            "bounds": (Bounds, "template layout all_bounds"),
        },
    )
