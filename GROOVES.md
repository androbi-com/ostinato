# Grooves: what measurements of real recordings tell us about musical feel

A sequencer puts every note exactly on its grid. Musicians don't, and in most music they aren't sloppy about it:
the small offsets from the grid are part of the style. Samba, Viennese waltz, a jazz ride cymbal and the drum
break on a soul record each have their own pattern, repeated beat after beat and recognised by every
listener raised on that music.

This document reviews studies that **measured** these patterns in recordings: onsets detected from audio and
compared with an even grid. It explains how the
[groove presets](src/ostinato/music/grooves.py) in Ostinato were derived from those measurements. Only studies with
a measurement behind them are used. Where a figure could not be checked against the paper itself, this is said.

## How a groove is measured

Two ways of describing the same thing appear in the literature:

- **Offsets from the grid ("microtiming").** Each note's onset is compared with its place on an even subdivision of
  the beat, and the difference is given in milliseconds or as a fraction of the beat. Samba research mostly works
  this way.
- **Uneven subdivision ("non-isochronous" beats).** The beat is divided into parts of unequal length, given as
  proportions (27 : 33 : 40) or, for two parts, as a *swing ratio* (long : short; 2 : 1 is the "triplet" swing).
  Jazz and West African research mostly works this way, and some authors argue it describes the music better:
  the uneven subdivision *is* the metre, not a deviation from it ([Polak 2010](#ref-polak2010)).

Ostinato stores a groove the first way: per step, an offset as an exact fraction of a step, repeated over the
pattern. The presets keep the figures of their studies exactly. The groove is written into each step's own timing
offset on the device, as finely as that device plays it: the virtual device exactly, a step sequencer perhaps
rounded to its own nudges. The /64 figures below are the offsets rounded to 1/64 of a step (about 1.6 %), for
reading. Both kinds of finding
convert to it:

- a **swing ratio r** puts the off-beat at r / (1 + r) of the pair, so it moves by **(2r / (1 + r) − 1)** of a step;
- **proportions** A : B : C … give onsets 0, A, A + B, …; their distance from the even positions, divided by the
  step, is the offset.

Because a groove is stored in steps, not milliseconds, it scales with the tempo. That matches what the studies find
for samba and jembe, and it is a simplification for jazz, where the swing ratio itself changes with the tempo (below).

## Samba: the early third and fourth sixteenth

Samba is played on a fast grid of four sixteenths per beat, and percussionists fill all of them. Since Gouyon
analysed 49 samba-de-roda excerpts from commercial CDs ([Gouyon 2007](#ref-gouyon2007)), study after study has found
the same thing: **the third and fourth sixteenths of each beat arrive early.**

The largest study, by [Naveda, Gouyon, Guedes and Leman (2011)](#ref-naveda2011), analysed **106 samba recordings**
(mean tempo 103 BPM). The recordings were filtered into low, mid and high frequency bands, roughly the surdo, the
middle instruments and the shakers and tamborins. In every band:

| Sixteenth | Mean offset (beats), low / mid / high band | At 103 BPM |
|---|---|---|
| 3rd | −0.026 / −0.031 / −0.032 | 16 / 18 / 19 ms early |
| 4th | −0.028 / −0.018 / −0.027 | 16 / 11 / 16 ms early |

They also found two smaller effects. In the low band (the surdo) the first sixteenth is slightly *late*. And the
timing speeds up and slows down slightly over two- and four-beat phrases.

[Haugen and Godøy (2014)](#ref-haugen2014) recorded a pandeiro player and a samba dancer with motion capture. In the
sound, the fourth sixteenth was clearly the **longest** of the four, and the first three did not differ from each
other. The percussionist's heel taps followed the beat and the fourth sixteenth. The dancer's steps followed the first
three, and seemed to copy the durations of the previous bar. The authors conclude that this timing is not a
deviation from an even pulse the musicians "really" hear. It is how samba's beat is shaped, in the music and in the
body.

**Preset "Samba"** (1/16 steps): `0, 0, −8, −6` /64, which is 0, 0, −12.5 %, −9.4 % of a sixteenth. These are the
means of the three bands in Naveda et al. The second sixteenth stays on the grid, because no study found it late.

**Presets per band:** "Samba: low band (surdo)" `0, 0, −7, −7`, "Samba: mid band (pandeiro, cavaquinho)"
`0, 0, −8, −5`, and "Samba: high band (shaker, tamborim)" `0, 0, −8, −7`. A beat's offset × 256 gives 1/64 of a
sixteenth. Each is meant for one track, under **per-track grooves** (see
[Laid back and pushed](#laid-back-and-pushed-timing-between-instruments)), so that every instrument plays its band's
timing.

The bands come from filtering the mix, not from separate instruments, so assigning a band to an instrument is an
approximation. The differences between the bands are small: at most 3/64 of a sixteenth, about 3 ms at 103 BPM.
Against straight timing they are clear: about 18 ms on the 3rd sixteenth. Two effects are not in the presets: the
surdo's slightly late first sixteenth (no checked figure) and the phrase-level speeding up and slowing down.

An example to try, on General MIDI at 103 BPM, every track one bar of sixteenths:

- the surdo: a low tom-like instrument, beat 1 short and beat 2 open and strong, with the low band;
- the cavaquinho: a steel-string guitar's syncopated chords, with the mid band;
- the drums: a shaker on every sixteenth (the 4th accented) and the tamborim's *teleco-teco*, with the high band.

The drums are one track, so everything on it shares the high band's timing.

## Jazz swing: a ratio that depends on the tempo

Swing is the long–short division of each beat's eighth notes. The textbook value is the triplet, 2 : 1. Measurements
show that real swing ratios depend on the instrument and above all on the tempo.

- [Friberg and Sundström (2002)](#ref-friberg2002) measured recordings by the Miles Davis Quintet, Wynton Marsalis
  and the Keith Jarrett Trio. At medium tempi the **drummers' ride cymbal swung at more than 2 : 1, the soloists at
  less**. The soloists were **late on the downbeats and together with the drummer on the upbeats**, which flattens
  their swing. The ratio falls as the tempo rises: high at slow tempi, approaching even eighths at very fast ones.
- [Honing and de Haas (2008)](#ref-honing2008) confirmed with expert drummers that the swing ratio is adapted to the
  tempo rather than kept constant.
- [Datseris et al. (2019)](#ref-datseris2019) recorded a professional jazz pianist on twelve standards. The average
  swing ratio per piece ran from **1.9–2.1 at 130–140 BPM** down to **1.6–1.7 at 160–190 BPM**.
- Their listening test is a warning against overdoing it. Versions with the pianist's timing *quantized* to his average
  swing ratio were rated as swinging slightly *more* than the originals, and doubled deviations as the least. The
  systematic ratio matters; random wobble does not. A follow-up ([Nelias et al. 2022](#ref-nelias2022)) analysed
  456 jazz performances and found the soloists' downbeats typically **delayed** against the rhythm section, with the
  off-beats together. In a listening test, musicians rated versions with delayed downbeats and synchronised off-beats
  as swinging most.
- [Corcoran and Frieler (2021)](#ref-corcoran2021) analysed the swing eighths of hundreds of solos in the Weimar Jazz
  Database. Their title, "Playing It Straight", summarises their conclusion that soloists swing much less than the
  textbook triplet.

**Presets "Jazz swing (medium tempo)"** `0, +21` /64 (+33 %) and **"Jazz swing (fast tempo)"** `0, +16` /64 (+25 %),
both on 1/8 steps. These are swing ratios of 2 : 1 and about 1.65 : 1. On sixteenth steps, swing beyond about 1.6 : 1
would need more than half a step, so these presets apply to tracks with eighth-note steps.

The presets give the ensemble's average swing. The ride-against-soloist difference that Friberg and Sundström
describe can be played with a **push / lay back** or **per-track grooves** (see [Laid back and pushed](#laid-back-and-pushed-timing-between-instruments)):
for example, the ride on the shared swing and a soloist's track with a flatter swing of its own, or laid back a little.
No preset holds these figures: the studies give them per recording, not as one pattern.

## Sixteenth swing in funk and soul drum breaks

Hip-hop is built on drum breaks sampled from funk and soul records. [Frane (2017)](#ref-frane2017) measured
**30 classic breaks** from that canon. Most of them swing their sixteenths, delaying every second one, but subtly:
the **median ratio is 1.2 : 1**, far from a triplet. Unlike in jazz, the amount of swing did not follow the tempo
(within the fairly narrow range of tempi in the corpus). The snare on beat 2 was often late, the one on beat 4 was
not. Frane also points out that swing is only heard where there are notes to swing: he calls the share of swung
positions that hold a note the *swing density*.

**Preset "Breakbeat sixteenth swing"** (1/16 steps): `0, +6` /64, which is +9.4 %, the median ratio 1.2 : 1. This is
the closest the measured literature comes to a "funk" preset. Danielsen's analysis of James Brown and Parliament
([Danielsen 2006](#ref-danielsen2006)) is the classic study of funk microrhythm, but it does not give a single
pattern that could be used as a preset.

**Preset "Breakbeat sixteenth swing with delayed 2"** (1/16 steps, one bar): the same swing, and the backbeat snare
on beat 2 slightly late. Frane gives beat 1 as **25.21 % of the bar** instead of 25 %, so beat 2 starts 0.21 % of the
bar late: 0.21 % × 16 sixteenths = 3.36 % of a sixteenth, rounded to `+2` /64 (3.1 %), about 5 ms at 100 BPM. Beat 4
stays on time, as in the study. A groove moves whole steps, so everything on beat 2 is late, not only the snare.

## The Viennese waltz: the second beat comes early

Players of Viennese waltzes are famous for not playing three even beats. The second beat comes early and the bar
has a lilt that follows the dance's long first step. [Bengtsson and Gabrielsson (1977)](#ref-bengtsson1977) measured
this in early timing studies.

[Yang (2022)](#ref-yang2022) compared **34 recordings of *The Blue Danube***. The Viennese orchestras, the Vienna
Philharmonic above all, play the three beats **short–long–medium, about 1 : 1.4 : 1.3**. The orchestras from
elsewhere play them nearly even. The style is regional, not a general property of waltzes.

**Preset "Viennese waltz"** (1/4 steps): the proportions 1 : 1.4 : 1.3 exactly, the second beat early by 7/37 of a
beat (18.9 %), the third by 2/37 (5.4 %); in 1/64 of a step `0, −12, −3`. On 1/8 steps the lag is sampled between the
beats: `0, −12, −24, −16, −7, −3` /64.

## Jembe music from Mali: uneven beats as metre

Rainer Polak measured jembe ensembles in Bamako over several years. In many pieces the beat is divided into
**unequal parts that keep their proportions across the whole performance**, while the tempo accelerates from about
135 to over 200 BPM ([Polak 2010](#ref-polak2010)).

- **Manjanin** (three pulses per beat): short–medium–long, a mean of **27 : 33 : 40** % of the beat in the lead
  jembe's fast passages at about 190 BPM. The deviation from beat to beat is only about 2 %. Of four lead drummers
  compared, three played short–medium–long and one leaned towards short–long–long. The accompanying second jembe plays its own 60 : 40.
- **Woloso** in the binary version (two pulses): long–short, **58 : 42** on average (53 : 47 to 58 : 42).
- **Sunun** (four pulses): short–medium–long–medium. This review could only confirm approximate ranges for it, so it
  is not a preset.

[Polak, London and Jacoby (2016)](#ref-polak2016) took about **43,000 onsets** from fifteen recordings of three
pieces. The ensembles were just as precise and stable in the uneven pieces as in the even one. To the players,
these beats are not "swung" versions of an even beat. The uneven beat is the reference itself.

**Presets "Jembe: Manjanin"** (triplet steps, 8T): `0, −12, −13` /64. **"Jembe: Woloso"** (1/8 steps): `0, +10` /64
(+16 %, the 58 : 42 pair).

## Laid back and pushed: timing between instruments

"Laid back" and "pushed" mean an instrument played slightly behind or ahead of the others, not a shape within the
beat. [Câmara, Nymoen, Lartillot and Danielsen (2020)](#ref-camara2020) asked **22 professional drummers** to play
the same back-beat laid-back, on the beat and pushed, against a metronome and against a band track. The onsets
followed the instruction for every drum. The band track drew out stronger timing than the metronome. And the
drummers changed their sound as well as their timing: laid-back snare strokes were longer, and intensity differed
between the styles. A sister study ([Câmara et al. 2020b](#ref-camara2020b)) found the same with 21 guitarists and 21
bassists. The papers describe these offsets in the range of tens of milliseconds.

Ostinato plays this per track, in two ways:

- **Push / lay back** (in both modes, the slider at the right of each track): the whole track early or late by up to
  half a sixteenth, in 1/64 of a sixteenth (the slider also shows milliseconds at the current tempo; a double-click
  puts it back on time). It is added to whatever groove the track plays. For Claude: `ostinato_set_groove` with
  `track` and `offset`, in % of a sixteenth.
- **Per-track grooves**, one of the two modes above the tracks (the other: *One groove for all*, one groove that each
  track plays or not). Each track's menu offers *straight*, the **measured** presets that go onto that track (played
  as they are), and **yours**: your own grooves, shown as tags under the tracks. *Add* makes one (an empty groove, a
  copy of one of your presets, or a copy of a measured one to change); a click on its tag shows it below to shape it
  or *Remove* it. Every track that plays it changes with it. Your groove sits on its own grid, so its length only has
  to divide the lengths of the tracks that play it: a two-bar groove for a clave cycle works, for example. Each mode
  keeps its own setup; the first switch to per-track grooves gives each track that played the one groove the same: a
  measured preset as it is, any other as a groove of yours. For Claude: `mode="per_track"`, `track` with `assign` (a
  measured preset, or one of yours), `pool_add`, `pool_remove` and `pool` (your groove that `percents`, `preset`,
  `swing`... change). The
  [son and salsa](#son-and-salsa-each-instrument-its-own-timing) example below uses it with measured figures.

A groove goes onto what plays: only the tracks that play a clip count (a track stopped by an empty cell of the grid
plays nothing, and the Groove tab says "no clip playing"; it keeps its place in the groove for when it plays again).
When a track starts a clip the groove does not fit (another step length, or a length that is not a multiple of the
groove's), that track plays straight, its row says **doesn't fit**, and *One groove for all* is no longer on all
tracks: the ones that fit keep it.

Câmara et al.'s laid-back and pushed offsets are not a preset: their exact numbers are in tables this review could
not read.

## Son and salsa: each instrument its own timing

[Poole (2021)](#ref-poole2021) measured three live son and salsa bands in their *montuno* sections, timing the bass
and the piano (or guitar) against the **bell**, the rhythm section's anchor, at each metric location of the two-bar
2:3 son clave cycle. The bass locks tightly to the bell (mean vector r ≈ 0.95), the piano or guitar less so (r ≈
0.85). Each instrument leans its own way, and some locations stand out: in one band the bass was 38 ms late on beat 4
of the two-side (the *ponche*) but on time on the three-side; in another the piano was 35 ms early on beat 1 of the
two-side. The leans differed between the bands, and so did what the musicians said they intended. The timing is
also interactive: after a tempo change the bass fell behind for a moment, then caught up.

This needs a groove **per instrument**, not one for all. In Ostinato, the bass and the piano each play a groove of
their own from the pool (a two-bar groove of 32 sixteenths fits the clave cycle), and the bell stays straight.
The example below is the HCD band (Poole's Tables 7 and 8), with the bass tumbao and the piano montuno of his Example 2
(the piano also attacks beats 1 and 3 of the two-side, where Poole measured it 35 and 22 ms early) and the clave for reference.
Poole gives the tempi in half notes (cut time; his Figure 9a says "minim bpm"): the HCD band's 100 is **200 quarter
notes a minute**, a usual salsa tempo, so a sixteenth lasts 75 ms and 1 ms = 64/75 of a sixteenth:

| Metric location (clave cycle) | 1 | 2 | 3 | 4 | 4& | 6 (2 of bar 2) | 6& | 8 | 8& |
|---|---|---|---|---|---|---|---|---|---|
| Bass vs bell (ms) | | −6 | | −19 | | −16 | +5 | −9 | |
| Bass, its groove (/64) | | −5 | | −16 | | −14 | +4 | −8 | |
| Piano vs bell (ms) | −35 | −20 | −22 | −10 | +15 | −6 | +23 | −22 | +4 |
| Piano, its groove (/64) | −30 | −17 | −19 | −9 | +13 | −5 | +20 | −19 | +3 |

Positive: later than the bell. Only the locations where both play were measured, so the other steps stay at 0.

**Presets "Son/salsa bass (2:3 clave, HCD band)"** and **"Son/salsa piano (2:3 clave, HCD band)"** (1/16 steps, two
bars) hold the "its groove" rows above. Each one is meant for one instrument's track, not for all of them. Set it
up this way:

1. Give the bass and the piano tracks a length of 32 sixteenths (or 64: the two bars repeat).
2. Choose *Per-track grooves*.
3. Set the bass track to the bass preset and the piano track to the piano preset (under *Measured*).
4. Leave the bell (and the clave) *straight*.

For Claude: `ostinato_set_groove` with `mode="per_track"`, then `track` and `assign="son_salsa_bass"` (and
`"son_salsa_piano"` for the piano).
The pattern must start on the two-side of the clave, as Poole's cycle does. The milliseconds were converted at
200 BPM, and the presets keep their proportions at other tempi.
Not modelled: the random spread around these means (standard deviations of 10 to 33 ms), tempo changes between
sections, a shift when the clave direction changes, and the musicians reacting to each other.

## Do listeners notice?

[Kilchenmann and Senn (2015)](#ref-kilchenmann2015) played funk and swing clips with altered microtiming to
**160 listeners** and measured their body movement. The effect was small to moderate, and it showed only in the
**music experts**. Together with the jazz study above, this suggests that a groove works through its **systematic
pattern**, not through random deviation. That is exactly what a preset provides, and why Ostinato's grooves are
stored as a fixed pattern rather than as humanising noise.

## The presets at a glance

| Preset | Steps | Values (rounded to 1/64 of a step; Ostinato keeps them exactly) | Measured in |
|---|---|---|---|
| Samba | 1/16 | 0, 0, −8, −6 | 106 samba recordings ([Naveda et al. 2011](#ref-naveda2011)) |
| Samba: low / mid / high band, one track's groove (per-track grooves) | 1/16 | 0, 0, −7, −7 / 0, 0, −8, −5 / 0, 0, −8, −7 | the same, per frequency band ([Naveda et al. 2011](#ref-naveda2011)) |
| Jazz swing (medium tempo) | 1/8 | 0, +21 | pianist, 130–140 BPM ([Datseris et al. 2019](#ref-datseris2019)) |
| Jazz swing (fast tempo) | 1/8 (or 1/16) | 0, +16 | pianist, 160–190 BPM ([Datseris et al. 2019](#ref-datseris2019)) |
| Breakbeat sixteenth swing | 1/16 | 0, +6 | 30 drum breaks ([Frane 2017](#ref-frane2017)) |
| Breakbeat sixteenth swing with delayed 2 | 1/16 | a bar: 0, +6 repeated, beat 2 (5th sixteenth) +2 | 30 drum breaks ([Frane 2017](#ref-frane2017)) |
| Son/salsa bass (2:3 clave, HCD band), one track's groove (per-track grooves) | 1/16 | two bars: −5, −16, −14, +4, −8 at the 5th, 13th, 21st, 23rd, 29th sixteenth | HCD band vs bell ([Poole 2021](#ref-poole2021)) |
| Son/salsa piano (2:3 clave, HCD band), one track's groove (per-track grooves) | 1/16 | two bars: −30, −17, −19, −9, +13, −5, +20, −19, +3 at the 1st, 5th, 9th, 13th, 15th, 21st, 23rd, 29th, 31st | HCD band vs bell ([Poole 2021](#ref-poole2021)) |
| Viennese waltz | 1/4 (or 1/8) | 0, −12, −3 | 34 *Blue Danube* recordings ([Yang 2022](#ref-yang2022)) |
| Jembe: Manjanin | 8T | 0, −12, −13 | jembe ensembles, Bamako ([Polak 2010](#ref-polak2010)) |
| Jembe: Woloso | 1/8 | 0, +10 | jembe ensembles, Bamako ([Polak 2010](#ref-polak2010)) |

**Finer grids.** A preset also goes onto a grid two, four or eight times finer: its lag is sampled at the extra
steps. It never goes onto a grid of the other kind (triplet feels onto binary steps, or the reverse), and never onto
a step length that would need more than half a step. The values stay exact; 1/64 of a step is
about 2 ms for a sixteenth at 120 BPM.

**Swing control and your own presets.** The Groove tab also has a **Swing** slider, a drum machine's swing: every
second step of the groove late by the same amount, the others on time. It works on a *pure swing* (straight is one:
**Straight** makes any groove one again) and keeps the groove's length. It shows the delay in % of a step and as a
drum machine's swing (50 % straight, about 67 % a triplet feel, 75 % the most). **Save as preset…** keeps any groove,
swung or set step by step, as a preset of yours: in `groove_presets.json` in the setup folder, listed under "Yours"
and deletable. Claude does the same with `ostinato_set_groove` (`swing`, `save_as`, `delete_preset`). These are not
measured feels, so they are not in the table above.

**Comparing and checking.** The switch at the top of the Groove tab, *Grooves on* / *Straight (all off)*, plays every
track straight for now: the grooves (in both modes) and the push / lay back are all kept, so you can hear a groove
against the grid and switch it back. **Reset** next to it removes them all: the one groove, the pool and every push /
lay back. Claude does the same with `ostinato_set_groove` (`bypass`, `reset`). Every track's length bar shows what
each step plays right now: no note (grey), or a note coloured by its timing, green on time, through yellow to deep
red at half a step early, through cyan to deep blue at half a step late. This includes the notes' own nudges, the
groove and the track's push / lay back.

## Open questions

- **Tempo dependence.** Jazz swing flattens as the tempo rises, so a preset in steps is right for one range of tempi.
  The two jazz presets cover medium and fast.
- **Per-instrument presets.** Several studies find different timing per instrument: the ride against the soloist in
  jazz, the surdo's late first sixteenth in samba, the jembe parts' different proportions. Per-track grooves can play
  all of these. Son/salsa (the bass and the piano of one band) and samba (per frequency band) have presets per
  instrument; the others are still one pattern for the ensemble.
- **Random spread and interaction.** The studies report a spread around each mean (Poole: 10 to 33 ms). Ostinato
  plays the means only, and so does not model looseness, tempo changes or musicians reacting to each other.
- **Missing figures.** Laid-back and pushed offsets ([Câmara et al. 2020](#ref-camara2020)), the samba pandeiro
  durations ([Haugen & Godøy 2014](#ref-haugen2014)) and jembe Sunun ([Polak 2010](#ref-polak2010)) would make further
  presets once their tables are checked.

## References

- <a id="ref-bengtsson1977"></a>Bengtsson, I., & Gabrielsson, A. (1977). Rhythm research in Uppsala. In *Music,
  Room, Acoustics* (Publication No. 17, pp. 19–56). Royal Swedish Academy of Music, Stockholm. Cited after
  [Yang 2022](#ref-yang2022); not read for this review.
- <a id="ref-camara2020"></a>Câmara, G. S., Nymoen, K., Lartillot, O., & Danielsen, A. (2020). Timing is
  everything… or is it? Effects of instructed timing style, reference and pattern on drum kit sound in groove-based
  performance. *Music Perception, 38*(1), 1–26. https://doi.org/10.1525/mp.2020.38.1.1
- <a id="ref-camara2020b"></a>Câmara, G. S., Nymoen, K., Lartillot, O., & Danielsen, A. (2020). Effects of
  instructed timing on electric guitar and bass sound in groove performance. *Journal of the Acoustical Society of
  America, 147*(2), 1028–1041. https://doi.org/10.1121/10.0000724
- <a id="ref-corcoran2021"></a>Corcoran, C., & Frieler, K. (2021). Playing it straight: Analyzing jazz soloists'
  swing eighth-note distributions with the Weimar Jazz Database. *Music Perception, 38*(4), 372–385.
  https://doi.org/10.1525/mp.2021.38.4.372
- <a id="ref-danielsen2006"></a>Danielsen, A. (2006). *Presence and Pleasure: The Funk Grooves of James Brown and
  Parliament*. Wesleyan University Press.
- <a id="ref-datseris2019"></a>Datseris, G., Ziereis, A., Albrecht, T., Hagmayer, Y., Priesemann, V., & Geisel, T.
  (2019). Microtiming deviations and swing feel in jazz. *Scientific Reports, 9*, 19824.
  https://doi.org/10.1038/s41598-019-55981-3 (preprint: https://arxiv.org/abs/1904.03442)
- <a id="ref-frane2017"></a>Frane, A. V. (2017). Swing rhythm in classic drum breaks from hip-hop's breakbeat
  canon. *Music Perception, 34*(3), 291ff. https://doi.org/10.1525/mp.2017.34.3.291
- <a id="ref-friberg2002"></a>Friberg, A., & Sundström, A. (2002). Swing ratios and ensemble timing in jazz
  performance: Evidence for a common rhythmic pattern. *Music Perception, 19*(3), 333–349.
  Summary with figures: https://www.speech.kth.se/music/performance/Texts/ensemble_swing.htm
- <a id="ref-gouyon2007"></a>Gouyon, F. (2007). Microtiming in "Samba de Roda": Preliminary experiments with
  polyphonic audio. *Brazilian Symposium on Computer Music (SBCM 2007)*.
  https://compmus.ime.usp.br/sbcm/2007/papers/sbcm-2007-17.pdf
- <a id="ref-haugen2014"></a>Haugen, M. R., & Godøy, R. I. (2014). Rhythmical structures in music and body movement
  in samba performance. *Proceedings of the 13th International Conference on Music Perception and Cognition (ICMPC
  13)*, Seoul.
- <a id="ref-honing2008"></a>Honing, H., & de Haas, W. B. (2008). Swing once more: Relating timing and tempo in
  expert jazz drumming. *Music Perception, 25*(5), 471–476. https://doi.org/10.1525/mp.2008.25.5.471
- <a id="ref-kilchenmann2015"></a>Kilchenmann, L., & Senn, O. (2015). Microtiming in swing and funk affects the body
  movement behavior of music expert listeners. *Frontiers in Psychology, 6*, 1232.
  https://doi.org/10.3389/fpsyg.2015.01232
- <a id="ref-naveda2011"></a>Naveda, L., Gouyon, F., Guedes, C., & Leman, M. (2011). Microtiming patterns and
  interactions with musical properties in samba music. *Journal of New Music Research, 40*(3), 225–238.
- <a id="ref-nelias2022"></a>Nelias, C., Sturm, E. M., Albrecht, T., Hagmayer, Y., & Geisel, T. (2022). Downbeat
  delays are a key component of swing in jazz. *Communications Physics, 5*, 237.
  https://doi.org/10.1038/s42005-022-00995-z
- <a id="ref-poole2021"></a>Poole, A. (2021). Groove in Cuban son and salsa performance. *Journal of the Royal
  Musical Association, 146*(1), 117–145. https://doi.org/10.1017/rma.2021.2
- <a id="ref-polak2010"></a>Polak, R. (2010). Rhythmic feel as meter: Non-isochronous beat subdivision in jembe
  music from Mali. *Music Theory Online, 16*(4).
  https://mtosmt.org/issues/mto.10.16.4/mto.10.16.4.polak.html
- <a id="ref-polak2016"></a>Polak, R., London, J., & Jacoby, N. (2016). Both isochronous and non-isochronous
  metrical subdivision afford precise and stable ensemble entrainment: A corpus study of Malian jembe drumming.
  *Frontiers in Neuroscience, 10*, 285. https://doi.org/10.3389/fnins.2016.00285
- <a id="ref-yang2022"></a>Yang, J. (2022). Viennese style in Viennese waltzes: An empirical study of timing in the
  recordings of *The Blue Danube*. *Musicologica Austriaca*.
  https://musau.org/parts/neue-article-page/view/135
