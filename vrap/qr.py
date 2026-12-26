"""Kode QR (mode byte, koreksi tingkat L, versi 1 sampai 10) untuk pendaftaran aplikasi autentikator. Digambar sebagai SVG tanpa skrip."""
# versi: (byte koreksi per blok, blok, byte data per blok, blok kedua, byte data blok kedua)
SPEC = {1: (7, 1, 19, 0, 0), 2: (10, 1, 34, 0, 0), 3: (15, 1, 55, 0, 0), 4: (20, 1, 80, 0, 0), 5: (26, 1, 108, 0, 0), 6: (18, 2, 68, 0, 0),
        7: (20, 2, 78, 0, 0), 8: (24, 2, 97, 0, 0), 9: (30, 2, 116, 0, 0), 10: (18, 2, 68, 2, 69)}
ALIGN = {1: (), 2: (6, 18), 3: (6, 22), 4: (6, 26), 5: (6, 30), 6: (6, 34), 7: (6, 22, 38), 8: (6, 24, 42), 9: (6, 26, 46), 10: (6, 28, 50)}
EXP, LOG = [1] * 512, [0] * 256
for _i in range(1, 512):
    _v = EXP[_i - 1] << 1
    EXP[_i] = _v ^ 0x11D if _v > 255 else _v
for _i in range(255):
    LOG[EXP[_i]] = _i


def remainder(data, n):
    gen = [1]
    for i in range(n):
        gen = [a ^ b for a, b in zip(gen + [0], [0] + [EXP[LOG[g] + i] if g else 0 for g in gen])]
    out = list(data) + [0] * n
    for i in range(len(data)):
        if out[i]:
            for j, g in enumerate(gen):
                out[i + j] ^= EXP[LOG[out[i]] + LOG[g]] if j and g else 0
    return out[-n:]


def bch(value, poly, bits):
    v = value << bits
    while v.bit_length() > bits:
        v ^= poly << (v.bit_length() - poly.bit_length())
    return value << bits | v


def matrix(text):
    raw = text.encode()
    for ver, (ec, b1, d1, b2, d2) in SPEC.items():
        size, count = b1 * d1 + b2 * d2, 16 if ver > 9 else 8
        if 4 + count + 8 * len(raw) <= 8 * size:
            break
    else:
        raise ValueError("teks terlalu panjang untuk kode QR")
    bits = f"{4:04b}{len(raw):0{count}b}" + "".join(f"{b:08b}" for b in raw)
    bits += "0" * min(4, 8 * size - len(bits))
    bits += "0" * (-len(bits) % 8)
    data = [int(bits[i:i + 8], 2) for i in range(0, len(bits), 8)]
    data += [(0xEC, 0x11)[i % 2] for i in range(size - len(data))]
    blocks, at = [], 0
    for n in [d1] * b1 + [d2] * b2:
        blocks.append(data[at:at + n])
        at += n
    checks = [remainder(b, ec) for b in blocks]
    stream = [b[i] for i in range(max(d1, d2)) for b in blocks if i < len(b)] + [c[i] for i in range(ec) for c in checks]

    n = 17 + 4 * ver
    m, fixed = [[0] * n for _ in range(n)], [[False] * n for _ in range(n)]

    def put(r, c, v):
        if 0 <= r < n and 0 <= c < n:
            m[r][c], fixed[r][c] = int(v), True
    for r0, c0 in ((0, 0), (0, n - 7), (n - 7, 0)):
        for r in range(-1, 8):
            for c in range(-1, 8):
                put(r0 + r, c0 + c, max(abs(r - 3), abs(c - 3)) in (0, 1, 3))
    for i in range(8, n - 8):
        put(6, i, i % 2 == 0)
        put(i, 6, i % 2 == 0)
    for r0 in ALIGN[ver]:
        for c0 in ALIGN[ver]:
            if (r0, c0) not in ((6, 6), (6, n - 7), (n - 7, 6)):  # tiga sudut sudah ditempati penanda besar
                for r in range(-2, 3):
                    for c in range(-2, 3):
                        put(r0 + r, c0 + c, max(abs(r), abs(c)) != 1)
    fmt = bch(0b01000, 0b10100110111, 10) ^ 0b101010000010010  # tingkat L, pola 0
    for i in range(15):
        v = fmt >> i & 1
        put(*((i, 8) if i < 6 else (i + 1, 8) if i < 8 else (n - 15 + i, 8)), v)
        put(*((8, n - 1 - i) if i < 8 else (8, 7) if i == 8 else (8, 14 - i)), v)
    put(n - 8, 8, 1)
    if ver > 6:
        info = bch(ver, 0b1111100100101, 12)
        for i in range(18):
            put(i // 3, n - 11 + i % 3, info >> i & 1)
            put(n - 11 + i % 3, i // 3, info >> i & 1)
    flow = iter("".join(f"{b:08b}" for b in stream))
    for k, right in enumerate(c for c in range(n - 1, 0, -2) for c in [c if c > 6 else c - 1]):
        for r in (range(n - 1, -1, -1) if k % 2 == 0 else range(n)):
            for c in (right, right - 1):
                if not fixed[r][c]:
                    m[r][c] = int(next(flow, "0")) ^ ((r + c) % 2 == 0)
    return m


def svg(text, label):
    m = matrix(text)
    n = len(m) + 8  # tepi kosong 4 kotak wajib ada supaya bisa dipindai
    path = "".join(f"M{c + 4} {r + 4}h1v1h-1z" for r, row in enumerate(m) for c, v in enumerate(row) if v)
    return f"<svg class=qr viewBox='0 0 {n} {n}' role=img aria-label='{label}' shape-rendering=crispEdges><path fill='#fff' d='M0 0h{n}v{n}H0z'/><path fill='#000' d='{path}'/></svg>"
