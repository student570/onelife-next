"""Phase 2C-3 Layer 2 Golden Cases: 80 unique real transitions from ../OneLifeData7."""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tests.golden.schema import GoldenCase  # noqa: E402

# Tuple: (file, actor, target, na, nt, decay, epoch, la, lt, ra, rt, no_a, no_t, move, dist)
_Spec = tuple[str, int, int, int, int, int, int, bool, bool, bool, bool, bool, bool, int, int]

_REAL_DECAY_SPECS: tuple[_Spec, ...] = (
    ("-1_1011.txt", -1, 1011, 0, 0, -1, 1, False, False, False, False, False, False, 0, 1),
    ("-1_1186.txt", -1, 1186, 0, 0, -1, 1, False, False, False, False, False, False, 0, 1),
    ("-1_122.txt", -1, 122, 0, 0, -1, 1, False, False, False, False, False, False, 0, 1),
    ("-1_1255_LT.txt", -1, 1255, 0, 1256, 2, 0, False, True, False, False, False, False, 3, 1),
    ("-1_1272_LT.txt", -1, 1272, 0, 1273, 1, 0, False, True, False, False, False, False, 0, 1),
    ("-1_1278_LT.txt", -1, 1278, 0, 4194, 2, 0, False, True, False, False, False, False, 0, 1),
    ("-1_1323_LT.txt", -1, 1323, 0, 1328, 3, 0, False, True, False, False, False, False, 2, 4),
    ("-1_1327_LT.txt", -1, 1327, 0, 1349, 3, 0, False, True, False, False, False, False, 0, 1),
    ("-1_1328_LT.txt", -1, 1328, 0, 1323, 3, 0, False, True, False, False, False, False, 0, 1),
    ("-1_1335_LT.txt", -1, 1335, 0, 1336, 3, 0, False, True, False, False, False, False, 0, 3),
    ("-1_1336_LT.txt", -1, 1336, 0, 1337, 4, 0, False, True, False, False, False, False, 0, 1),
    ("-1_1338_LT.txt", -1, 1338, 0, 1339, 3, 0, False, True, False, False, False, False, 0, 1),
    ("-1_1339_LT.txt", -1, 1339, 0, 1341, 3, 0, False, True, False, False, False, False, 0, 2),
    ("-1_1341_LT.txt", -1, 1341, 0, 1339, 3, 0, False, True, False, False, False, False, 1, 2),
    ("-1_1349_LT.txt", -1, 1349, 0, 1350, 4, 0, False, True, False, False, False, False, 0, 1),
    ("-1_1350.txt", -1, 1350, 0, 0, 300, 0, False, False, False, False, False, False, 0, 1),
    ("-1_1351.txt", -1, 1351, 0, 1351, 3, 0, False, False, False, False, False, False, 1, 1),
    ("-1_1351_LT.txt", -1, 1351, 0, 1325, 3, 0, False, True, False, False, False, False, 0, 1),
    ("-1_1353.txt", -1, 1353, 0, 1353, 8, 0, False, False, False, False, False, False, 1, 1),
    ("-1_1353_LT.txt", -1, 1353, 0, 1325, 8, 0, False, True, False, False, False, False, 1, 1),
    ("-1_1357.txt", -1, 1357, 0, 1356, 1, 0, False, False, False, False, False, True, 0, 1),
    ("-1_1359.txt", -1, 1359, 0, 1351, 1, 0, False, False, False, False, False, False, 0, 1),
    ("-1_1360.txt", -1, 1360, 0, 1338, 1, 0, False, False, False, False, False, False, 0, 1),
    ("-1_1361.txt", -1, 1361, 0, 0, 300, 0, False, False, False, False, False, False, 0, 1),
    ("-1_1362.txt", -1, 1362, 0, 0, 300, 0, False, False, False, False, False, False, 0, 1),
    ("-1_1368.txt", -1, 1368, 0, 560, 30, 0, False, False, False, False, False, False, 0, 1),
    ("-1_137.txt", -1, 137, 0, 0, -1, 1, False, False, False, False, False, False, 0, 1),
    ("-1_1370.txt", -1, 1370, 0, 149, 1, 0, False, False, False, False, False, False, 0, 1),
    ("-1_1371.txt", -1, 1371, 0, 134, 1, 0, False, False, False, False, False, False, 0, 1),
    ("-1_1372.txt", -1, 1372, 0, 560, 3, 0, False, False, False, False, False, False, 0, 1),
    ("-1_1375.txt", -1, 1375, 0, 0, 600, 0, False, False, False, False, False, False, 0, 1),
    ("-1_1379.txt", -1, 1379, 0, 0, 120, 0, False, False, False, False, False, False, 0, 1),
    ("-1_1385.txt", -1, 1385, 0, 764, 1, 0, False, False, False, False, False, False, 0, 1),
    ("-1_1388.txt", -1, 1388, 0, 560, 1, 0, False, False, False, False, False, False, 0, 1),
    ("-1_1389.txt", -1, 1389, 0, 1378, 1, 0, False, False, False, False, False, False, 0, 1),
    ("-1_142.txt", -1, 142, 0, 141, 30, 0, False, False, False, False, False, True, 0, 1),
    ("-1_1421.txt", -1, 1421, 0, 775, 11, 0, False, False, False, False, False, False, 0, 1),
    ("-1_1422.txt", -1, 1422, 0, 780, 11, 0, False, False, False, False, False, False, 0, 1),
    ("-1_143.txt", -1, 143, 0, 141, 30, 0, False, False, False, False, False, True, 0, 1),
    ("-1_1435.txt", -1, 1435, 0, 1435, 3, 0, False, False, False, False, False, False, 2, 4),
)

_REAL_CRAFT_SPECS: tuple[_Spec, ...] = (
    ("1120_1115.txt", 1120, 1115, 235, 3902, 0, 0, False, False, False, True, False, False, 0, 1),
    ("1120_3902.txt", 1120, 3902, 235, 3902, 0, 0, False, False, False, True, False, False, 0, 1),
    ("1137_1101.txt", 1137, 1101, 235, 1101, 0, 0, False, False, False, True, False, False, 0, 1),
    ("1137_1138.txt", 1137, 1138, 235, 1101, 0, 0, False, False, False, True, False, False, 0, 1),
    ("1160_1176.txt", 1160, 1176, 0, 1176, 0, 0, False, False, False, True, False, False, 0, 1),
    ("1160_235.txt", 1160, 235, 0, 1176, 0, 0, False, False, False, True, False, False, 0, 1),
    ("1178_4936.txt", 1178, 4936, 236, 4938, 0, 0, False, False, False, True, False, False, 0, 1),
    ("1178_4938.txt", 1178, 4938, 236, 4938, 0, 0, False, False, False, True, False, False, 0, 1),
    ("1206_1312.txt", 1206, 1312, 0, 1312, 0, 0, False, False, False, True, False, False, 0, 1),
    ("1206_235.txt", 1206, 235, 0, 1312, 0, 0, False, False, False, True, False, False, 0, 1),
    ("1226_2128.txt", 1226, 2128, 235, 2128, 0, 0, False, False, False, True, False, False, 0, 1),
    ("1226_2128_LT.txt", 1226, 2128, 235, 2127, 0, 0, False, True, False, True, False, False, 0, 1),
    ("1228_2128.txt", 1228, 2128, 209, 2128, 0, 0, False, False, False, True, False, False, 0, 1),
    ("1228_2128_LT.txt", 1228, 2128, 209, 2127, 0, 0, False, True, False, True, False, False, 0, 1),
    ("1262_235.txt", 1262, 235, 0, 3904, 0, 0, False, False, False, True, False, False, 0, 1),
    ("1262_3368.txt", 1262, 3368, 0, 3390, 0, 0, False, False, False, False, False, False, 0, 1),
    ("1267_338.txt", 1267, 338, 0, 1268, 0, 0, False, False, False, False, False, False, 0, 1),
    ("126_124.txt", 126, 124, 0, 127, 0, 0, False, False, False, False, False, False, 0, 1),
    ("126_227.txt", 126, 227, 0, 127, 0, 0, False, False, False, False, False, False, 0, 1),
    ("1272_1274.txt", 1272, 1274, 0, 3419, 0, 0, False, False, False, False, False, False, 0, 1),
    ("127_108.txt", 127, 108, 107, 158, 0, 0, False, False, False, False, False, False, 0, 1),
    ("127_109.txt", 127, 109, 107, 159, 0, 0, False, False, False, False, False, False, 0, 1),
    ("1289_1280.txt", 1289, 1280, 1295, 1280, 0, 0, False, False, False, False, False, False, 0, 1),
    ("1289_291.txt", 1289, 291, 0, 1288, 0, 0, False, False, False, False, False, False, 0, 1),
    ("1290_1291.txt", 1290, 1291, 0, 1291, 0, 0, False, False, False, True, False, False, 0, 1),
    ("1290_236.txt", 1290, 236, 0, 1291, 0, 0, False, False, False, True, False, False, 0, 1),
    ("1292_1291.txt", 1292, 1291, 235, 1296, 0, 0, False, False, False, False, False, True, 0, 1),
    ("1292_1305.txt", 1292, 1305, 235, 1308, 0, 0, False, False, False, False, False, True, 0, 1),
    ("1294_1293.txt", 1294, 1293, 0, 1293, 0, 0, False, False, False, True, False, False, 0, 1),
    ("1294_236.txt", 1294, 236, 0, 1293, 0, 0, False, False, False, True, False, False, 0, 1),
    ("1295_1291.txt", 1295, 1291, 0, 1291, 0, 0, False, False, False, True, False, False, 0, 1),
    ("1295_236.txt", 1295, 236, 0, 1291, 0, 0, False, False, False, True, False, False, 0, 1),
    ("1297_1247.txt", 1297, 1247, 235, 1298, 0, 0, False, False, False, False, False, False, 0, 1),
    ("1297_1478.txt", 1297, 1478, 235, 1903, 0, 0, False, False, False, False, False, False, 0, 1),
    ("1298_85.txt", 1298, 85, 1299, 85, 0, 0, False, False, False, False, False, False, 0, 1),
    ("1300_291.txt", 1300, 291, 1300, 1287, 0, 0, False, False, False, False, False, False, 0, 1),
    ("1300_291_LA.txt", 1300, 291, 235, 1287, 0, 0, True, False, False, False, False, False, 0, 1),
    ("252_1286.txt", 252, 1286, 252, 4148, 0, 0, False, False, True, False, False, False, 0, 1),
    ("235_1286.txt", 235, 1286, 252, 4148, 0, 0, False, False, True, False, False, False, 0, 1),
    ("235_1287.txt", 235, 1287, 1300, 4148, 0, 0, False, False, True, False, False, False, 0, 1),
    ("1001_987.txt", 1001, 987, 917, 988, 0, 0, False, False, False, False, False, False, 0, 1),
)


def _to_cases(specs: tuple[_Spec, ...], prefix: str, cat: str) -> tuple[GoldenCase, ...]:
    out: list[GoldenCase] = []
    for i, sp in enumerate(specs):
        (fn, act, tgt, na, nt, dec, ep, la, lt, ra, rt, noa, notg, mv, dist) = sp
        out.append(
            GoldenCase(
                id=f"{prefix}_{i:02d}_{fn[:-4]}",
                category=cat,
                input={
                    "actor": act,
                    "target": tgt,
                    "last_use_actor": la,
                    "last_use_target": lt,
                    "reverse_use_actor": ra,
                    "reverse_use_target": rt,
                    "no_use_actor": noa,
                    "no_use_target": notg,
                    "move": mv,
                    "desired_move_dist": dist,
                },
                expected_output={
                    "new_actor": na,
                    "new_target": nt,
                    "auto_decay_seconds": dec,
                    "epoch_auto_decay": ep,
                },
                source_ref=f"OneLifeData7/transitions/{fn}",
            )
        )
    return tuple(out)


GOLDEN_2C3_LAYER2_CASES: tuple[GoldenCase, ...] = _to_cases(
    _REAL_DECAY_SPECS, "l2_2c3_decay", "real_decay"
) + _to_cases(_REAL_CRAFT_SPECS, "l2_2c3_craft", "real_craft")
