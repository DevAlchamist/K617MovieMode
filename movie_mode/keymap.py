"""Physical 61-key layout and COL08 matrix slot mapping for the Redragon K617 Fizz."""

from dataclasses import dataclass
from typing import Dict, Iterable, List, Tuple

VOLATILE_REPORT_ID = 0x08
VOLATILE_HEADER = bytes((0x08, 0x0A, 0x7A, 0x01))
VOLATILE_SLOTS = 126
VOLATILE_REPORT_LEN = 4 + VOLATILE_SLOTS * 3  # 382 bytes


@dataclass(frozen=True)
class KeyDef:
    """Represents a single physical key on the 61-key Redragon K617 Fizz."""

    key_id: str
    name: str
    slot: int       # Column-major matrix index (0..125) used by COL08
    nx: float       # Normalized horizontal center [0.0, 1.0]
    ny: float       # Normalized vertical center [0.0, 1.0]


# Derived from C:\Program Files (x86)\Redragon K617-RGB\Cfg.ini [KEY] rects & col_slot (parts[7]).
# Bounding box across all 61 keys: x in [12, 547], y in [14, 188].
_MIN_X, _MAX_X = 12.0, 547.0
_MIN_Y, _MAX_Y = 14.0, 188.0


def _norm(x1: int, y1: int, x2: int, y2: int) -> Tuple[float, float]:
    cx = (x1 + x2) * 0.5
    cy = (y1 + y2) * 0.5
    return (
        max(0.0, min(1.0, (cx - _MIN_X) / (_MAX_X - _MIN_X))),
        max(0.0, min(1.0, (cy - _MIN_Y) / (_MAX_Y - _MIN_Y))),
    )


_RAW_KEYS: List[Tuple[str, str, int, int, int, int, int]] = [
    # Row 0 (Number row)
    ("K1",  "Esc",       13,  14,  37,  42,  1),
    ("K2",  "1",         49,  14,  73,  42,  7),
    ("K3",  "2",         85,  14, 109,  42, 13),
    ("K4",  "3",        122,  14, 146,  42, 19),
    ("K5",  "4",        158,  14, 182,  42, 25),
    ("K6",  "5",        195,  14, 219,  42, 31),
    ("K7",  "6",        232,  15, 256,  43, 37),
    ("K8",  "7",        268,  14, 292,  42, 43),
    ("K9",  "8",        304,  14, 328,  42, 49),
    ("K10", "9",        341,  14, 365,  42, 55),
    ("K11", "0",        378,  14, 402,  42, 61),
    ("K12", "-",        414,  14, 438,  42, 67),
    ("K13", "=",        450,  14, 474,  42, 73),
    ("K14", "Backspace",487,  14, 546,  42, 79),
    # Row 1 (QWERTY)
    ("K15", "Tab",       13,  51,  54,  79,  2),
    ("K16", "Q",         67,  51,  91,  79,  8),
    ("K17", "W",        104,  51, 128,  79, 14),
    ("K18", "E",        140,  51, 164,  79, 20),
    ("K19", "R",        177,  50, 201,  78, 26),
    ("K20", "T",        213,  50, 237,  78, 32),
    ("K21", "Y",        250,  50, 274,  78, 38),
    ("K22", "U",        286,  50, 310,  78, 44),
    ("K23", "I",        322,  50, 346,  78, 50),
    ("K24", "O",        359,  51, 383,  79, 56),
    ("K25", "P",        395,  51, 419,  79, 62),
    ("K26", "[",        432,  51, 456,  79, 68),
    ("K27", "]",        468,  51, 492,  79, 74),
    ("K28", "\\",       505,  51, 547,  79, 80),
    # Row 2 (ASDF)
    ("K29", "CapsLock",  14,  86,  65, 114,  3),
    ("K30", "A",         77,  87, 101, 115,  9),
    ("K31", "S",        113,  87, 137, 115, 15),
    ("K32", "D",        149,  87, 173, 115, 21),
    ("K33", "F",        186,  87, 210, 115, 27),
    ("K34", "G",        223,  87, 247, 115, 33),
    ("K35", "H",        259,  87, 283, 115, 39),
    ("K36", "J",        296,  87, 320, 115, 45),
    ("K37", "K",        332,  87, 356, 115, 51),
    ("K38", "L",        368,  87, 392, 115, 57),
    ("K39", ";",        405,  87, 429, 115, 63),
    ("K40", "'",        441,  87, 465, 115, 69),
    ("K41", "Enter",    478,  87, 546, 115, 81),
    # Row 3 (ZXCV)
    ("K42", "LShift",    14, 123,  83, 151,  4),
    ("K43", "Z",         94, 123, 118, 151, 10),
    ("K44", "X",        132, 123, 156, 151, 16),
    ("K45", "C",        168, 123, 192, 151, 22),
    ("K46", "V",        204, 123, 228, 151, 28),
    ("K47", "B",        240, 123, 264, 151, 34),
    ("K48", "N",        277, 123, 301, 151, 40),
    ("K49", "M",        313, 123, 337, 151, 46),
    ("K50", ",",        349, 123, 373, 151, 52),
    ("K51", ".",        386, 123, 410, 151, 58),
    ("K52", "/",        422, 123, 446, 151, 64),
    ("K53", "RShift",   459, 123, 546, 151, 82),
    # Row 4 (Bottom row)
    ("K54", "LCtrl",     12, 160,  44, 188,  5),
    ("K55", "LWin",      59, 160,  91, 188, 11),
    ("K56", "LAlt",     105, 160, 137, 188, 17),
    ("K57", "Space",    150, 160, 364, 188, 35),
    ("K58", "RAlt",     377, 160, 409, 188, 53),
    ("K59", "Fn",       423, 160, 456, 188, 59),
    ("K60", "App",      468, 160, 501, 188, 77),
    ("K61", "RCtrl",    514, 160, 547, 188, 83),
]

KEYS: Tuple[KeyDef, ...] = tuple(
    KeyDef(kid, name, slot, *_norm(x1, y1, x2, y2))
    for kid, name, x1, y1, x2, y2, slot in _RAW_KEYS
)

KEY_BY_NAME: Dict[str, KeyDef] = {k.name: k for k in KEYS}
KEY_BY_SLOT: Dict[int, KeyDef] = {k.slot: k for k in KEYS}


def build_volatile_frame(
    slot_colors: Dict[int, Tuple[int, int, int]],
    extra_slots: Iterable[Tuple[int, Tuple[int, int, int]]] = (),
) -> bytearray:
    """Build a 382-byte COL08 volatile RGB feature report packet.

    All unused matrix slots remain zeroed.
    """
    pkt = bytearray(VOLATILE_REPORT_LEN)
    pkt[0:4] = VOLATILE_HEADER
    for slot, (r, g, b) in slot_colors.items():
        if 0 <= slot < VOLATILE_SLOTS:
            off = 4 + slot * 3
            pkt[off] = max(0, min(255, int(r)))
            pkt[off + 1] = max(0, min(255, int(g)))
            pkt[off + 2] = max(0, min(255, int(b)))
    for slot, (r, g, b) in extra_slots:
        if 0 <= slot < VOLATILE_SLOTS:
            off = 4 + slot * 3
            pkt[off] = max(0, min(255, int(r)))
            pkt[off + 1] = max(0, min(255, int(g)))
            pkt[off + 2] = max(0, min(255, int(b)))
    return pkt
