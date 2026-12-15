from vigia.backoff import Backoff


def test_espera_crece_si_falla_rapido_y_se_reinicia_si_aguanta():
    b = Backoff(base=10, maximum=300, healthy_after=120)
    assert [b.next_delay(1) for _ in range(7)] == [10, 20, 40, 80, 160, 300, 300]
    assert b.next_delay(600) == 10  # la conexión aguantó 10 min: vuelve a empezar
