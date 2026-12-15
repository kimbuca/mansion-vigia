from vigia.detector import SpikeDetector


def feed(det, start, seconds, per_second, text="hola", paid_every=0):
    """Simula `per_second` mensajes por segundo durante `seconds` segundos."""
    for s in range(seconds):
        for i in range(per_second):
            paid = paid_every and i % paid_every == 0
            det.add_message(text, bool(paid), start + s + i / (per_second + 1))


def run_polls(det, start, seconds):
    events = []
    for s in range(seconds + 1):
        events += det.poll(start + s)
    return events


def make(**kw):
    return SpikeDetector(bucket_seconds=10, baseline_minutes=5, sensitivity=2.5,
                         cooldown_seconds=180, keywords=["pelea", "😱"], **kw)


def test_ritmo_normal_no_dispara():
    det = make()
    t0 = 1_000_000.0
    feed(det, t0, 600, 20)
    assert run_polls(det, t0, 600) == []


def test_pico_de_chat_dispara_una_vez():
    det = make()
    t0 = 1_000_000.0
    feed(det, t0, 300, 20)               # 5 min normales
    feed(det, t0 + 300, 30, 80, "PELEA 😱")  # 30 s de explosión
    feed(det, t0 + 330, 60, 20)
    events = run_polls(det, t0, 390)
    assert len(events) == 1              # el cooldown evita avisos repetidos
    ev = events[0]
    assert ev.reason == "chat"
    assert 300 <= ev.ts - t0 <= 320
    assert "pelea" in ev.top_terms


def test_no_dispara_durante_calentamiento():
    det = make()
    t0 = 1_000_000.0
    feed(det, t0, 20, 5)
    feed(det, t0 + 20, 10, 200)
    assert run_polls(det, t0, 30) == []


def test_superchats_pesan_mas():
    det = make(paid_weight=8.0)
    t0 = 1_000_000.0
    feed(det, t0, 300, 20)
    feed(det, t0 + 300, 20, 20, paid_every=2)  # mismo ritmo, pero mitad son superchats
    events = run_polls(det, t0, 320)
    assert len(events) == 1


def test_salto_de_espectadores():
    det = make(viewer_jump_pct=12.0)
    t0 = 1_000_000.0
    for m in range(6):
        det.add_viewers(1_500_000, t0 + m * 60)
    det.add_viewers(1_800_000, t0 + 6 * 60)
    events = det.poll(t0 + 6 * 60)
    assert [e.reason for e in events] == ["viewers"]


def test_chat_pequeno_no_dispara_por_ruido():
    det = make()
    t0 = 1_000_000.0
    # chat casi vacío: 1 mensaje cada 10 s, y luego 8 de golpe → no debe ser "viral"
    for s in range(0, 300, 10):
        det.add_message("hola", False, t0 + s)
    for i in range(8):
        det.add_message("hola", False, t0 + 301 + i)
    assert run_polls(det, t0, 320) == []
