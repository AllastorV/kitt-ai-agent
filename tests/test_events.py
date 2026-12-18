import threading

from kitt.core.events import EventBus, KittState


def test_event_bus_state_and_amplitude_clamping():
    bus = EventBus()
    seen_states = []
    seen_amps = []
    bus.subscribe_state(lambda s, d: seen_states.append((s, d)))
    bus.subscribe_amplitude(lambda v: seen_amps.append(v))
    assert bus.current_state == KittState.IDLE
    bus.set_state(KittState.SPEAKING, "tts")
    bus.emit_amplitude(1.5)
    bus.emit_amplitude(-0.2)
    bus.emit_amplitude(0.45)
    assert bus.current_state == KittState.SPEAKING
    assert seen_states == [(KittState.SPEAKING, "tts")]
    assert seen_amps == [1.0, 0.0, 0.45]


def test_event_bus_thread_safety():
    bus = EventBus()
    received = []
    bus.subscribe_amplitude(lambda v: received.append(v))

    def worker():
        for i in range(50):
            bus.emit_amplitude(i / 50.0)

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(received) == 200
