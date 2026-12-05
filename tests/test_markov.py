"""The constrained Markov chain (music/markov.py) against brute force, the harmony of a pattern (music/harmony.py),
and the other tracks a run can read."""
import itertools
import random
from fractions import Fraction

import pytest

from ostinato.model import Event, Grid, Key, Note, Sequence
from ostinato.music import harmony as H
from ostinato.music import markov as MK

# ---------------------------------------------------------------- the chain


def small_chain(phi, per_position=False):
    start = [0.5, 0.3, 0.2]
    m = [[0.1, 0.6, 0.3], [0.5, 0.2, 0.3], [0.3, 0.3, 0.4]]
    m2 = [[0.7, 0.2, 0.1], [0.1, 0.1, 0.8], [0.2, 0.5, 0.3]]
    return MK.ConstrainedChain(start, (lambda i: m2 if i % 2 else m) if per_position else m, phi)


def brute(chain):
    """Every sequence's weight, normalized."""
    seqs = list(itertools.product(range(chain.S), repeat=chain.N))
    w = {s: chain.weight(s) for s in seqs}
    t = sum(w.values())
    return {s: v / t for s, v in w.items()}


@pytest.mark.parametrize("per_position", [False, True])
def test_sampling_distribution_is_exact(per_position):
    phi = [[1, 1, 1], [1, 0.3, 0], [0.5, 1, 1], [0, 1, 1]]  # (soft and hard)
    chain = small_chain(phi, per_position)
    want = brute(chain)
    for s, p in want.items():
        assert chain.probability(s) == pytest.approx(p, abs=1e-12)
    assert sum(chain.probability(s) for s in want) == pytest.approx(1)


def test_free_chain_is_the_markov_chain():
    chain = small_chain([[1, 1, 1]] * 3)
    s = (0, 1, 2)
    assert chain.probability(s) == pytest.approx(0.5 * 0.6 * 0.3)


def test_hard_constraints_always_hold():
    phi = [[0, 1, 1], [1, 1, 1], [1, 0, 1], [1, 0, 0]]
    chain = small_chain(phi)
    rng = random.Random(4)
    for _ in range(300):
        s = chain.sample(rng)
        assert s[0] != 0 and s[2] != 1 and s[3] == 0
    assert MK.ConstrainedChain([1, 1, 1], [[1, 0, 0], [0, 1, 0], [0, 0, 1]], [[1, 1, 1]] * 2).sample() in (
        [0, 0], [1, 1], [2, 2])


def test_unsatisfiable_found_before_sampling():
    # only 0 -> 0 and 1 -> 2 exist: a 1 at position 1 cannot be followed by a 1 at position 2
    m = [[1, 0, 0], [0, 0, 1], [0, 0, 1]]
    chain = MK.ConstrainedChain([1, 1, 1], m, [[1, 1, 1], [0, 1, 0], [0, 1, 0]])
    with pytest.raises(MK.Unsatisfiable) as e:
        chain.sample()
    assert e.value.position == 1
    with pytest.raises(MK.Unsatisfiable) as e:
        MK.ConstrainedChain([1, 0], [[1, 0], [0, 1]], [[1, 0], [0, 1]]).backward()
    assert e.value.position == 0
    with pytest.raises(MK.Unsatisfiable):
        MK.ConstrainedChain([0, 1], [[1, 0], [0, 1]], [[1, 0], [1, 1]]).best()
    with pytest.raises(ValueError):
        MK.ConstrainedChain([1], [[1]], [])


@pytest.mark.parametrize("per_position", [False, True])
def test_best_is_the_heaviest_sequence(per_position):
    for phi in ([[1, 1, 1]] * 4, [[1, 0.2, 1], [0.1, 1, 1], [1, 1, 0.5], [0, 1, 1]]):
        chain = small_chain(phi, per_position)
        want = brute(chain)
        top = max(want.values())
        assert want[tuple(chain.best())] == pytest.approx(top)


def test_long_chain_does_not_underflow():
    S, N = 12, 1024
    m = MK.normalized([[1.0 / (1 + abs(a - b)) for b in range(S)] for a in range(S)])
    phi = [[0.01] * S for _ in range(N)]
    phi[-1] = [1.0 if s == 0 else 0.0 for s in range(S)]
    chain = MK.ConstrainedChain([1] * S, m, phi)
    s = chain.sample(random.Random(1))
    assert len(s) == N and s[-1] == 0 and len(chain.best()) == N


def test_tempered():
    rows = [[1, 3, 0]]
    assert MK.tempered(rows, 1) == [[0.25, 0.75, 0.0]]
    sharp, flat = MK.tempered(rows, 0.5)[0], MK.tempered(rows, 2)[0]
    assert sharp[1] > 0.75 > flat[1] and sharp[2] == flat[2] == 0.0
    assert MK.normalized([[0, 0]]) == [[0.0, 0.0]]


# ---------------------------------------------------------------- harmony

@pytest.mark.parametrize("notes,bass,name", [
    ([62, 65, 69, 72], 62, "Dm7"), ([55, 59, 62, 65], 55, "G7"), ([60, 64, 67, 71], 60, "Cmaj7"),
    ([64, 67, 72], 64, "C/E"), ([59, 62, 65, 69], 59, "Bø7"), ([59, 62, 65, 68], 59, "B°7"),
    ([62, 65, 72], 62, "Dm7"), ([55, 59, 65], 55, "G7"), ([60, 67], 60, "C5"), ([60, 65, 67], 60, "Csus4"),
    ([57, 60, 64, 67], 57, "Am7"), ([60, 64, 67, 69], 60, "C6"), ([60, 61, 62], 60, "{C C# D}"),
])
def test_name_chord(notes, bass, name):
    assert H.name_chord(notes, bass % 12).name() == name


def test_names_spelled_in_the_key():
    assert H.name_chord([58, 62, 65], 10).name(Key(5, "major")) == "Bb"
    assert H.name_chord([58, 62, 65], 10).name() == "Bb"  # (no key: the fewest accidentals, not A#-C##-E#)
    assert H.name_chord([63, 67, 70, 74], 3).name(Key(0, "natural minor")) == "Ebmaj7"


def prog(steps=16):
    """Dm7 G7 Cmaj7 (held two beats), in quarter-note events on a 1/16 grid."""
    ev = [Event(Fraction(0), Fraction(1), [Note(p) for p in (62, 65, 69, 72)]),
          Event(Fraction(1), Fraction(1), [Note(p) for p in (59, 62, 65, 67)]),
          Event(Fraction(2), Fraction(2), [Note(p) for p in (59, 60, 64, 67)])]
    return Sequence("chords", Fraction(steps, 4), ev, Grid(Fraction(1, 4), steps, "1/16"))


def test_chords_by_step():
    ch = H.chords_by_step(prog(), Fraction(1, 4), 16)
    assert [c.name() for c in ch[::4]] == ["Dm7", "G7/B", "Cmaj7/B", "Cmaj7/B"]
    assert [(a, n, c.name()) for a, n, c in H.segments(ch)] == [(0, 4, "Dm7"), (4, 4, "G7/B"), (8, 8, "Cmaj7/B")]
    # a longer melody: the chords loop; eighths: two per beat
    ch = H.chords_by_step(prog(), Fraction(1, 2), 16)
    assert [c.name() for c in ch[:2]] == ["Dm7", "Dm7"] and ch[8].name() == "Dm7"


def test_chords_hold_over_rests_and_single_notes():
    seq = prog()
    seq.events[0].start, seq.events[0].length = Fraction(1, 2), Fraction(1, 2)  # (Dm7 from the third step...)
    seq.events[1] = Event(Fraction(1), Fraction(1, 4), [Note(43)])  # (one note after it: Dm7 goes on)
    seq.events.insert(0, Event(Fraction(0), Fraction(1, 4), [Note(50)]))  # (before it: the last chord, Cmaj7)
    ch = H.chords_by_step(seq, Fraction(1, 4), 16)
    names = [c.name() for c in ch]
    assert names[0] == names[1] == "Cmaj7/B" and names[2] == "Dm7" and names[5] == "Dm7"
    assert H.chords_by_step(Sequence("melodic", Fraction(4), [Event(Fraction(0), Fraction(1), [Note(60)])]),
                            Fraction(1, 4), 4) == [None] * 4
    assert H.chords_by_step(Sequence("melodic", Fraction(0)), Fraction(1, 4), 2) == [None, None]


def test_a_chord_held_over_the_loop():
    seq = Sequence("chords", Fraction(4), [Event(Fraction(3), Fraction(2), [Note(60), Note(64), Note(67)]),
                                           Event(Fraction(1), Fraction(1), [Note(62), Note(65), Note(69)])])
    names = [c.name() for c in H.chords_by_step(seq, Fraction(1), 4)]
    assert names == ["C", "Dm", "Dm", "C"]  # (C from beat 4 sounds on into the next pass's first beat)


# ---------------------------------------------------------------- the other tracks a run can read

def test_a_run_reads_the_other_tracks(sloop):
    from ostinato import generative as G
    from ostinato.session import Session

    b, _ = sloop
    s = Session(b)
    cls = G.get("melodic_swapper")
    _, ctx = s.engine._context(2, cls, cls.load_config())
    assert 2 not in ctx.tracks and sorted(ctx.tracks) == [t.track for t in s.tracks() if t.track != 2]
    assert not ctx.tracks._read  # (nothing read until asked)
    other = ctx.tracks[1]
    assert other.events and other.events == s.read(1).events and other.meter is not None and ctx.tracks[1] is other
    other.events.clear()
    assert s.read(1).events  # (a copy)
    with pytest.raises(KeyError):
        ctx.tracks[2]


def test_chords_outside_the_key_spelled_by_their_notes():
    c, cm = Key(0, "major"), Key(0, "natural minor")
    name = lambda notes, key: H.name_chord(notes, notes[0] % 12).name(key)  # noqa: E731
    # i-VI-III-VII on a C major track: Eb and Bb, not D# and A#
    assert [name(n, c) for n in ([60, 63, 67], [60, 63, 68], [58, 63, 67], [58, 62, 65])] == [
        "Cm", "Ab/C", "Eb/Bb", "Bb"]
    assert name([61, 65, 68], c) == "Db" and name([63, 67, 70, 73], c) == "Eb7"
    assert name([66, 70, 73], c) == "F#" and name([66, 70, 73], cm) == "Gb"  # (a tie: as the key's accidentals)
    assert name([62, 66, 69], c) == "D" and name([64, 68, 71], cm) == "E"  # (in the key: as there)
