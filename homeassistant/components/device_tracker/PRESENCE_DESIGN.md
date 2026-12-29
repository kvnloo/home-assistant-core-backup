# Design — the shared presence module in Core

**Status.** Draft design document — the seed of a design PR against Home Assistant Core,
and of the architecture discussion MartinHjelmare asked #184912 be settled in (§5): nothing
lands before that discussion happens.
Not implemented. This document is the specification: where it and the current code
disagree, this document is the target.

**References.** All citations to ubus source files and to the ubus `DESIGN.md` refer to
the open ubus PR #199757 (branch `multizone`); that code is not on `dev`. All other
citations refer to Home Assistant `dev`. The integration-facing how-to — which functions
to call, when — is drafted in the sibling `IMPLEMENTORS.md`.

**The proposal in one paragraph.** This PR asks Core for a new capability that scanner
integrations cannot responsibly build for themselves: a **shared presence adjudication
engine** — a reusable module that merges the evidence one scanner integration collects
across its zones into one integration-wide verdict for presence, applies the `consider_home`
window each integration declares as its keep-home window, and exposes the result through
`PresenceScannerEntity` (§6.4). Verdicts are keyed per integration; cross-integration merging is
out of scope (§5). The
*machinery* is new to Core — no shared adjudication engine exists there today — but the
*behavior* it delivers is not: a device staying `home` through a brief gap rather than
flapping to `not_home` is a grace period Core owned in its legacy YAML device tracker and
lost in the config-entry rewrite (§1). A working implementation of the engine already
exists in an open ubus PR, with a rule-by-rule spec and a test suite; this proposal is to
land that machinery in Core, where the `consider_home` constants already live, as a
capability every scanner integration can use.

---

## 1. The problem: integrations flap, or embed a state machine

`consider_home` is a grace window: a device stays reported `home` for *W* seconds after
its last confirmed presence, absorbing the gaps that are not absence — a battery-powered
sensor that does not answer every scan, a phone roaming between access points, a router
rebooting, a client re-authenticating. Without it, those gaps become `not_home`, and
`not_home` is costly: it races Person's zone attribution, fires "everybody away"
automations spuriously, and reads as a real departure to security logic.

**Grace periods have always been Core's domain.** The legacy YAML device-tracker platform
had `consider_home` as a first-class, platform-level setting (`legacy.py:568`, default
180 s at `const.py:85`). A device stayed home until its window elapsed since `last_seen`
(`Device.stale`, `legacy.py:930-938`); a periodic pass re-evaluated stale devices and
flipped them to `not_home` (`DeviceTracker.async_update_stale`, `:752-762`;
`Device.mark_stale`, `:940-944`). The grace was Core's mechanism, applied per device, with
a per-call override on the `see` service. It was never the integration's job.

**The rewrite left integrations to fend for themselves.** `ScannerEntity` itself dates to
2019 (#24584); what landed in 2026.6 was the split that made the base extendable —
`BaseScannerEntity` (#171063, 2026-05-20) and the relocation of the classes out of
`device_tracker.config_entry` (#171857, 2026-05-26). Integrations moved onto the bases
piecemeal and followed on their own schedules (ubus only in #175799, 2026.11).
`ScannerEntity` derives state from an integration-supplied `is_connected` with **no grace**:
`not is_connected` → `STATE_NOT_HOME` (`entity.py:503-517`). The grace period was either lost
or pushed onto each integration — and an integration that re-derives it is doing exactly what
Core told integrations not to do (§2). kristbaum, on ubus's still-open multizone PR:
`consider_home` is
"a real lost feature, since the transitions to the new integration formats." ([#199757](https://github.com/home-assistant/core/pull/199757#issuecomment-8074637684))

**The current situation, plainly.** Every config-entry scanner integration today either
flaps (no grace) or embeds a device state machine to avoid flapping (grace in the
integration). The first is broken for users; the second is what the ubus PR did — and it
is why that PR grew a ~1,000-line engine that reviewers now say does not belong in an
integration (§2, §3).

---

## 2. Why integrations cannot fix it themselves

The layer decision rests on two recorded positions — an HA-team member's closing ruling
on #184912 and an active contributor's ask on the still-open #199757 — plus a bot review
of that PR; justification enough for this proposal:

**State calculation is Core's, not the integration's.** MartinHjelmare closed the luci
attempt to restore `consider_home` inside an integration ([#184912](https://github.com/home-assistant/core/pull/184912#discussion_r4359472498)) with the reason on the
record: *"We don't allow calculating state in integrations that integrate devices or
services. The consider home option doesn't exist in the Luci API as I understand it but is
a virtual setting to filter the device state."* `consider_home` is not a property of the
device — no router exposes a grace setting — it is a Core-level filtering rule. Each
integration re-deriving it is duplicated, inconsistent, and on the wrong side of the line.
The ruling was made about luci — state calculated from an API that does not expose
`consider_home` — and this proposal extends it one step: if state calculation is Core's,
grace filtering is too. That extension is this design's argument, not a settled ruling;
the seven integrations re-deriving grace were never told otherwise.
The status quo proves it: all seven config-entry integrations re-implement the grace
check their own way — int seconds in ping (`ping/device_tracker.py:46-48`), float seconds
in fritz (`fritz/coordinator.py:696-702`), nmap_tracker
(`nmap_tracker/__init__.py:208-210`), asuswrt (`asuswrt/router.py:144-158`, `:318-325`),
vodafone_station (`vodafone_station/coordinator.py:38`, `:95-120`), netgear
(`netgear/router.py:80-83`, `:219`), and keenetic_ndms2
(`keenetic_ndms2/router.py:107-109`, `device_tracker.py:116`). But only five import Core's
constants, and unevenly: ping, fritz, nmap_tracker, asuswrt and vodafone_station import
both `CONF_CONSIDER_HOME` and `DEFAULT_CONSIDER_HOME` from this component; netgear imports
neither and defines its own pair (`netgear/const.py:17-19`); keenetic_ndms2 imports only
`DEFAULT_CONSIDER_HOME` and redefines `CONF_CONSIDER_HOME` itself
(`keenetic_ndms2/const.py:4,13`).
kristbaum's ask ([#199757](https://github.com/home-assistant/core/pull/199757#issuecomment-8074637684)) is the same from the contributor side — kristbaum is a ubus code owner, not HA-team: integrations "aren't meant to do
this," so it needs "a core patch, for all integrations."

The proposal standardizes no option surface: each integration keeps its own schema, default,
floor and ceiling, and the module never re-validates what it is handed (§6.3). Adoption is a
per-integration follow-up that changes no stored option and retires no validation — what it
replaces is the per-integration re-implementation of the grace *check* (§2's first ruling),
plus, where one exists, a duplicated definition of Core's constants. The legacy YAML path is
untouched too (§7).

**An integration should be a thin wrapper.** Copilot's review of the ubus PR ([#199757](https://github.com/home-assistant/core/pull/199757#discussion_r5061764768)) makes the
same point from the code side: the engine and `poll_queue.py` "embed a substantial device
state machine and scheduler in Core rather than keeping the integration a thin wrapper…
agree on the library boundary with maintainers before expanding this integration." Copilot's
own proposed destination was a library — extract "the reusable presence rules and poll
scheduler into a library, keeping Home Assistant registry and entity wiring in the
integration" — and this design takes the rules half and deliberately does not take it
outside Core: the rules are not registry-free. Verdicts render into Core's entity base,
`PresenceScannerEntity` (§6.4), and `in_zones` feeds Person (§5), so a library outside Core
would split the mechanism from the base it feeds — the same objection §5 levels at
`helpers/`.
The boundary Copilot flagged is real; in-component Core placement is this design's answer
to it. (The poll-scheduler half is out of scope here: the ask is the presence module alone.)

The ubus `DESIGN.md` §4 concedes the principle — the adjudication is "Home Assistant
product logic," not protocol — and rules `aioubus` out on two narrower grounds: that
boundary, and a single-consumer one (extracting the API into `aioubus` "would encode HA's
product decisions into a protocol library for a single consumer"), ending with an escape
hatch — "if a second consumer ever appears, the adjudication can be lifted into `aioubus`
then." The stronger case is this design's own: an `aioubus` client owns one router's
transport and session, so no single client holds the whole view of the monitored space —
adjudication *is* the merged view above the clients, and a merged view lives above the
library no matter how many consumers appear. The escape hatch remains in principle; a Core
component that every scanner integration consumes is the pattern Core already has for it.

So the mechanism cannot live in an integration, and it cannot live in a protocol library.
That leaves the one place Core already puts cross-integration device logic: the
`device_tracker` component, which is where the constants already are (§3).

---

## 3. Antecedents — why this capability is grounded, not speculative

The capability is new to Core, but it is not a guess. Four antecedents de-risk it: the
behavioral target already exists in legacy form, Core already owns the option vocabulary,
the architectural boundary is already drawn, and a working implementation already exists —
in an open PR, with a rule-by-rule spec, not yet in Core.

**The legacy `consider_home` is the direct antecedent.** The mechanism in §1 is the exact
behavior the new engine targets. The proposed module generalizes it rather than replacing it:
a single zone with one sightseer — the thing that sees devices for the integration —
and a finite `consider_home` reduces to the legacy
*platform-level* rule — `home` until the window elapses without a sighting, then `not_home`
(the degenerate case is tested in §9). Legacy's other two tiers — per-device overrides in
`known_devices.yaml` and per-call grace via the `see` service — are not reproduced;
per-device window overrides are deferred (§10). The degenerate case reproduces the
grace-period behavior as a special case, not a parallel implementation.

**Core already owns the vocabulary.** `CONF_CONSIDER_HOME` ("consider_home") and
`DEFAULT_CONSIDER_HOME` (180 s) live in `device_tracker/const.py:84-85` and are exported
in the component's `__all__` (`__init__.py:93,98`). The constants survived the rewrite;
only the mechanism did not. The proposal lands the mechanism in the component that already
declares the option.

**The boundary is already drawn and defended.** #184912 established that state
calculation is Core's job; ubus `DESIGN.md` §4 established that product logic lives in
Core, not in a protocol library. The proposal extends the first ruling to presence and
respects the second — it is the boundary Copilot's review asks the maintainers to confirm,
and the two maintainer comments above (§2) are the direction it is proposed to take.

**A working implementation exists — the extraction is the real work.** The presence rule
— active sighting, `Seen(D)`, absence attestation, scoped veto, the three state rules, the
window as the single time constant — is implemented today in ubus, in an
open PR, with a rule-by-rule spec (ubus `DESIGN.md` §8) and a test plan that ports
wholesale. The shared module takes the adjudication half and drops the ubus-specific
machinery — the scoped veto, the absence attestation and the witness deadline (§6.2) — so
the port simplifies as well as relocates. Calling that "a relocation of working code" would
undersell it: the actual
effort is the *extraction* — genericizing the vocabulary (router → reporter, MAC →
`tracked_device_id`), separating adjudication from the Home Assistant glue it is currently
tangled with, defining the callback seams (§6.2), and specifying the `_dynamic_attributes()`
extension point on the base class (§6.4). That is design work, and this document scopes it as such. The placement precedent
is solid regardless: `device_tracker` is already the shared surface integrations consume
(`ScannerEntity`, `AsyncSeeCallback`, the `see` service).

---

## 4. The proposal — a new Core capability

This PR asks Core for a capability that integrations cannot responsibly build for
themselves (§2) and that Core does not have today.

| New capability | What it gives Core | Kind |
|---|---|---|
| **Presence module (`MergedPresence`)** | A reusable, evidence-based presence-adjudication engine — per-zone merge across every sightseer serving the zone, two presence modes (time-governed or report-governed), the integration's declared `consider_home` window applied verbatim — that every scanner integration consumes through `PresenceScannerEntity` (§6.4) | HA product logic |

**Why it belongs in Core.** This is the machinery behind the `consider_home` grace period
kristbaum asked for and that today's integrations either do without or re-implement badly:
one module, one entity base (`PresenceScannerEntity`), owned by the component that already
declares the option. The first target consumer is committed: the proposal author is committed to rebasing
#199757 onto the module — the PR itself will consume `MergedPresence`, replacing its
in-engine adjudication, rather than landing first as a bridge version (§7). That is the
author's own commitment on their own draft PR, not an independent integrator decision; the
independent signal for the extraction is kristbaum's ask (§2), and the design-PR review is
where any further consumer commitment gets weighed. The machinery is
new to Core and already prototyped in working code, so it is not a speculation.

The review that prompted this design also flagged the PR's embedded poll queue. That
extraction is not part of this proposal — the ask here is the presence module alone.

---

## 5. Why this boundary

**Why the `device_tracker` component.** The verdict contract is device_tracker's: state is
the zone's identity, and `in_zones` — Core's `DeviceTrackerEntityStateAttribute` — is what
Person's `latest_connected` keys on (a CONNECTION-type tracker with non-empty `in_zones`,
most recent first). Person filters trackers by state string (`STATE_UNKNOWN`/`STATE_UNAVAILABLE`),
so availability reaches it through `state`, not a separate flag; it never reads a scanner
provenance attribute. The option name and
default already live in `device_tracker/const.py` and are exported. MartinHjelmare ([#184912](https://github.com/home-assistant/core/pull/184912#discussion_r4359472498))
suggested that, if the setting is needed for many device tracker integrations, it
"could possibly then be a central setting part of the device tracker integration," to be
settled in an architecture discussion. `helpers/merged_presence.py` is the alternative worth engaging honestly: nothing
functionally breaks if the module lives there and `device_tracker` re-exports
`PresenceScannerEntity`.
The cost is placement, and it is concrete: the module's verdicts are meaningless outside
this component — they render into tracker states via `PresenceScannerEntity`, and
`in_zones` feeds Person — and that base extends this component's `ScannerEntity`, while
Core's `helpers/` convention is shared logic that is *not* entity-coupled. Splitting the
mechanism from its exclusive consumer surface, across two trees, buys nothing today; if
the surface ever outgrows device tracking, the module moves then. The module is
`merged_presence.py` in this component, class `MergedPresence` (naming settled; §10).
`aioubus` is ruled out by ubus `DESIGN.md` §4 (product logic, not protocol) and, more
strongly, by this design's structural point: no single `aioubus` client holds the whole
view of the monitored space that adjudication merges (§2).

**Why one module per integration.** `Seen(D)`, windows, and ownership are integration-scoped,
so the module is instantiated per integration in `hass.data[<domain>]` — exactly how ubus's
`PresenceEngine` lives today. Verdicts are keyed within one integration — the integration
is the facet that owns the entities and entity ids its verdicts render into (§6.4) — and
cross-integration merging is out of scope (§10). Two integrations tracking the same phone
would still split Person's `latest_connected` by recency; that residual is accepted as a
known limitation of per-integration adjudication while cross-integration merging is
deferred (§10). Person's recency split across multiple trackers is its intended behavior,
not a Core deficiency this design proposes to fix.
`tracked_device_id`s stay opaque strings so a future merger could key on them.

**Why integration-declared windows.** The window is a property of the *evidence source*,
not the device or the installation, and two facts fix that:

- The module applies the window to clients with **no enabled entity** — Core's scanner
  default is born-disabled (`ScannerEntity._attr_entity_registry_enabled_default = False`,
  `entity.py:574`) and the module still adjudicates every client — so an entity-owned
  window would be invisible exactly where it is needed.
- The window varies per config entry — a user setting up a router-monitoring integration
  binding seen devices to the `zone.home` may want 180 seconds of grace presence, while
  he might want another config entry surveiling `zone.vacation_home` to only consider
  in the zone seen devices for a maximum of 60 seconds  of grace — and a roaming device's
  sightings are judged by the window declared when each was reported.

What the window is *not* is a Core-owned schema. The seven status-quo integrations validate
`consider_home` in incompatible ways — ping and netgear a bare `int`; fritz, asuswrt and
vodafone_station `Clamp(0, 900)`; nmap_tracker `Range(1, 21600)` against a user-configurable
10–3600 s scan interval; ubus a floor of 60 s with no ceiling — and one shared schema would
either be the weakest common denominator or would force every integrator to change its
validation. §2's ruling is about the adjudication *machinery*, not the option schema; so
the schema stays with the integration and the module consumes what it is handed:

| Layer | Owner | Holds |
|---|---|---|
| Definition + validation | the integration | its own schema, default, floor/ceiling, live application — all unchanged by adoption |
| Value | config entry options | the user's window, JSON-serializable, in the integration's own stored form |
| Declaration | the integration, per poll report | the effective window as a `timedelta`, or `PERSISTENT` when polling is disabled (§6.2) |
| Consumption | `MergedPresence` | the declared window verbatim — never re-validated, floored or ceilinged (§6.3) |

This is already how ubus behaves (`_async_update_listener`, `__init__.py:519-535`); under
per-publish windows that listener simply makes the next publish carry the new window (§6.3),
and adoption removes only the duplicated constants.

---

## 6. The shape of shared presence

### 6.1 Vocabulary and data model

The shared module — `device_tracker/merged_presence.py`, class `MergedPresence` — speaks
in neutral terms; ubus maps its vocabulary onto it (MAC →
`tracked_device_id`, router address → `reporter.reporting_device`, host_name → an
`attributes` entry,
HA zone entity → `zone_id`).

`tracked_device_id` is a device-unique identifier the integration supplies for each device
it tracks — a MAC address in ubus's case. It is deliberately *not* called `device_id`: in
Core that name belongs to the device registry's `DeviceEntry.id`, a different identifier
owned by a different system. The module never touches the device registry; it only carries
this opaque id through to verdicts and suggested ownership. The same opacity applies to
`reporting_device` within the `reporter` record (§6.5).

The integration reports through **two functions** (§6.2): `publish`, called after each
successful poll, and `failure`, called when a poll fails. The **sightseer** is the thing
that sees devices for the integration — a router in ubus, the scanner itself in a
single-target integration — and every report names one by an opaque string id.
A publish carries one sightseer's
view of one zone — the devices it saw, when, and how long those sightings stay valid. There
is no `ZonePresence` envelope and no completeness flag: the module aggregates a zone from the
latest report of **each** of its sightseers, so one sightseer's view is never mistaken for
the zone's.

```python
class Reporter(TypedDict):
    """Where a presence claim came from — the `reporter` attribute (§6.5)."""
    config_entry_id: str   # the config entry doing the tracking
    reporting_device: str  # the sightseer's opaque id; by convention its address (ubus: router address)

@dataclass(frozen=True, slots=True)
class Sighting:
    """One device observed by one sightseer in one poll. The zone, entry,
    sightseer and timestamp are per-publish, not per-sighting (§6.2)."""
    tracked_device_id: str
    attributes: Mapping[str, Any] | None = None
    # JSON-serializable per-device data tied to this sighting (ubus: host_name,
    # fritz: last_time_reachable, nmap: reason) — carried and rendered by the
    # module, never interpreted (§6.5)

@dataclass(frozen=True, slots=True)
class Persistent:
    """Sentinel `window`: presence is report-governed (polling disabled), not
    window-governed (§6.2). One instance, exported as `PERSISTENT`."""
PERSISTENT = Persistent()

@dataclass(frozen=True, slots=True)
class PresenceVerdict:
    state: str | None    # STATE_HOME / zone friendly name / STATE_NOT_HOME / None (unavailable = available=False, not a state value)
    available: bool
    in_zones: list[str]  # claimed zone + enclosing zones; empty when not home
    reporter: Reporter | None  # provenance of the fresh claim (§6.5); None when aged out
    attributes: Mapping[str, Any] | None  # the active sighting's (§6.5); persists
    # through aging — only the reporter clears with the claim; rendered only when available
```

**State contract.** The claimed zone's friendly name, except the home zone which is
`STATE_HOME`, while the device is present; `not_home` when presence ends; `unavailable`
when it cannot be determined. **`unavailable` is represented as `available=False`:**
`STATE_UNAVAILABLE` is never a `state` value — Core derives it from the availability flag
(`_stringify_state`, `helpers/entity.py:1108-1109`) and, by the same rule, strips the entity
of every attribute (`helpers/entity.py:1163`). So an unavailable verdict renders bare: the
verdict still carries `in_zones` and `attributes` module-side, but none of it reaches the
state machine until the device is available again (§6.5). When the claimed zone's entity is
gone at evaluation time the claim fails: the verdict is `unavailable` with `in_zones` empty —
the device cannot be named for a zone that no longer exists (ubus's rule,
`engine.py:802-805`; the base applies the same convention to a removed static zone option,
`entity.py:538-542`). `in_zones` leads
with the claimed zone plus its enclosing
zones (`zone.async_get_enclosing_zones`) and is **empty whenever the device is not home** —
load-bearing, because Person's `latest_connected` adopts a stale `in_zones`. There is no
attestation object and no scoped veto: a verdict falls out directly from the device's latest
sighting, its sightseers' health, and when each last published, under whichever mode applies
(§6.2).

**Validity.** In polling-enabled mode a sighting stamped `at` with window `W` is valid until
`at + W`; the module records that absolute deadline, which is what makes `earliest_deadline`
(§6.2) a single clock query over a list of deadlines. In persistent mode a sighting carries
no deadline — presence lasts exactly as long as the sightseer keeps listing the device.

**Retention.** Validity bounds one sighting; this bounds the list. At every re-evaluation
the module prunes each device's sightings to the still-fresh (`at + window` > now) plus the
single latest-by-`at` — the latest is kept even after it lapses, for the tie-break's `L`
anchor and §6.5's persisted attributes. Every fresh sighting is kept, not just the latest per
sightseer, because a window change (§6.3) can leave an older long-window sighting outliving a
newer short-window one. A device with nothing fresh left collapses to `(L, attributes)`; the
eviction predicate (§6.2) drops the record outright once it is also unsubscribed and
unreferenced. The prune is lossless — under vouching-by-omission no rule reads a lapsed
non-latest sighting (the tie-break consumes only `L` and each sightseer's last-publish
timestamp and health mark) — so a device's retained sightings are bounded by its window and
poll cadence, independent of uptime.

### 6.2 The `MergedPresence` API

```python
class MergedPresence:
    """One per integration, in hass.data[domain]. In: zone topology plus the two
    reports below. Out: verdicts. Owns the presence rules and the expiry clock."""

    def __init__(                                       # the two seams, injected once
        self, hass: HomeAssistant, *,
        on_tracked_device_transfer: Callable[[str, str | None, str | None], None],
        is_referenced: Callable[[str], bool],
    ) -> None: ...

    # -- zone topology in (setup, not per-poll) --
    def register_zone(self, *, zone_id: str, entry_id: str) -> None  # re-registering retires the entry's previous zone
    def withdraw_entry(self, entry_id: str) -> None     # retire this entry's sightseers
    def forget_entry(self, entry_id: str) -> None       # ...for good
    def seed_devices(self, entry_id: str, tracked_device_ids: Iterable[str]) -> None

    # -- the integration's two recurring calls --
    def publish(                                        # after each successful poll
        self, *, entry_id: str, zone_id: str, sightseer: str,
        at: datetime,          # tz-aware (UTC); the end of the poll
        window: timedelta | Persistent, sightings: Iterable[Sighting],
    ) -> None
    def failure(self, *, entry_id: str, zone_id: str, sightseer: str) -> None  # a poll failed

    # -- verdicts out --
    def subscribe(self, tracked_device_id: str, on_verdict) -> CALLBACK_TYPE  # bootstraps
    def get_verdict(self, tracked_device_id: str) -> PresenceVerdict          # side-effect free
    def earliest_deadline(self, now: datetime) -> datetime | None  # earliest pending transition
    def reevaluate(self) -> None                                   # re-adjudicate now; delivers changes
```

**The two reports.** `publish` is called after each successful poll and carries one
sightseer's view of one zone: `entry_id` and `zone_id` say which zone, `sightseer` is the
sightseer's opaque id — by convention its address (a router's host/port/url in ubus), and
the same string across that sightseer's publishes and failures (§6.5) — `at` is the
end-of-poll timestamp — tz-aware UTC, like every datetime Core passes around — `window` is
the `consider_home` this poll's sightings are valid for
(or `PERSISTENT`), and `sightings` are the devices seen, each with optional
JSON-serializable `attributes` the module carries and renders without interpreting
(§6.1, §6.5). `failure` is called when a poll
fails and names the same `entry_id` / `zone_id` / `sightseer`; it carries no devices, because
a failed poll saw nothing.

**Two modes, chosen by `window`.** A `timedelta` window means **polling-enabled**: presence
is time-governed. `PERSISTENT` means **polling-disabled**: presence is report-governed. The
module decides each device from its latest sighting and its sightseer's health, under the mode
that applies:

| Mode | A device is home while… | It leaves home when… |
|---|---|---|
| Polling-enabled (`window` = timedelta) | any sightseer of the zone has a sighting of it with `at + window` still in the future | that sighting expires — `not_home` if any sightseer of the zone vouches for the absence (healthy and publishing after the device's last sighting), else `unavailable` (tie-break below) |
| Persistent (`window` = `PERSISTENT`) | any sightseer of the zone lists it in its latest report | no sightseer of the zone lists it anymore — `not_home` immediately; a failed poll leaves the last report standing |

**Aggregation is per zone, across sightseers.** The module never treats one sightseer's report
as the zone's. It collects every sightseer's latest report for a zone and evaluates each
device against the union: a device stays home while *any* sightseer still vouches for it, and
leaves home only when none does. This is what makes multi-router zones and roaming work — a
device dropped by one router but still listed by another in the same zone is home, not
absent. A device seen by sightseers in two zones is present per zone, and its reported zone
follows the latest fresh sighting.

**Sightseer health.** `failure` marks that sightseer unhealthy; the next successful `publish`
from it clears the mark. Health is read **at evaluation time** — the current mark, never
reconstructed at sighting time: a sightseer that failed after its last successful `publish`
is unhealthy now, and its earlier omissions vouch for nothing, however healthy it was when it
made them. This is what the single-sightseer reduction below requires (a seer that failed is
`unavailable` even if it published moments before failing), and it keeps the verdict a function
of state the module already holds.

**Expiry tie-break — vouching by omission** (polling-enabled, multi-sightseer). When a
device's last fresh sighting expires — no sighting of it in the zone has `at + window` still
in the future — the verdict resolves per device across the zone's sightseers. Let `L` be the
device's **latest sighting time** in the zone: the max `at` over its recorded sightings, the
last evidence it was present, which under mixed windows can be a different sighting from the
one that tripped the timer. A sightseer **vouches for the absence** iff, at evaluation time,
it is **healthy** and its last successful `publish` for the zone has `at` **strictly after
`L`**. Such a publish necessarily omitted the device — a later sighting would make `L` newer
and its own sighting still fresh — so the seer looked after the last evidence of presence and
did not see it; that omission *is* the vouch. The device resolves `not_home` iff at least one
sightseer of the zone vouches, and `unavailable` when none does (no source vouches for the
absence).

Two properties fall out. The anchor is an **event time** (`L` and the publish timestamps), not
a clock read, so a late re-evaluation widens nothing. And the rule never has to **pick one
"expiring sighting"**: when several share the expiry instant (possible under mixed windows),
`L` and the vouch set are evaluated once over the whole zone, so the verdict is independent of
which sighting tripped the timer. The module records each sightseer's last successful `publish`
timestamp beside its health mark — the same events already set and clear that mark, so this is
one field per sightseer, not new plumbing.

A single sightseer **that is still polling** reduces to the simple rule: expired + healthy
(and publishing after `L`) → `not_home`; expired + failed → `unavailable`. One refinement over
the naive reduction: a seer that went **silent** without failing — no `publish` after `L`, no
`failure` — vouches for nothing, so the device resolves `unavailable`, not `not_home`; a seer
that stopped looking cannot vouch for the absence. In persistent mode nothing
consumes the health mark and no timer expires, so `failure` has no observable effect there:
the sightseer's last report simply stands until its next successful `publish`.

**Worked examples — polling-enabled expiry.** One zone throughout; `W` = window; times in seconds; the verdict is the
one at expiry. The first four are the common cases, the rest the corners the rule has to get
right:

| # | Case | Setup | Verdict | Why |
|---|---|---|---|---|
| 1 | Single live seer, healthy | A sights @0 (W=300), keeps publishing omitting; no failure | `not_home` @300 | L=0; A healthy, last publish > 0 → vouches |
| 2 | Single seer, failed | A sights @0, then `failure` before expiry | `unavailable` @300 | A unhealthy at evaluation → vouches for nothing |
| 3 | Roaming holds home | A sights @0, B sights @100, both healthy (W=300) | `home` until @400, then `not_home` | B's @100 is fresh until 400; at 400 L=100 and a healthy seer vouches |
| 4 | Union: one drops, one lists | A omits the device, B sights it @200 (fresh) | `home` | A fresh sighting keeps it home; per-zone union |
| 5 | Divergent: last seer unhealthy | A healthy sights @0; B sights @100, fails @200 (W=300) | `not_home` @400 | L=100; A healthy and publishing after 100 → vouches, though B saw it last |
| 6 | Conservative under witness | As #5, but A alone already `not_home` @300 | `not_home` @400 | Adding unrelated unhealthy B does not downgrade a known absence |
| 7 | Failed then recovered | B sights @100, fails @200, recovers @350 (publishes omitting) | `not_home` @400 | Recovery clears the mark; B healthy, last publish 350 > L=100 → vouches |
| 8 | Failed, stayed failed, sole seer | B sights @100, fails @200, no recovery; no other seer | `unavailable` @400 | B unhealthy → vouches for nothing; no other seer |
| 9 | Silent seer, no failure | A sights @0, then stops publishing; no `failure` | `unavailable` @300 | A healthy but last publish = 0, not > L=0 → vouches for nothing |
| 10 | Seer stopped before L | A omits until @50 then silent; B sights @100, fails @200 | `unavailable` @400 | L=100; A's last publish 50 < L → cannot vouch as of L |
| 11 | Never-seen new seer vouches | Device last sighted @0 by A, then A silent; new router C publishes omitting it @50 (C never saw it), healthy | `not_home` | A silent → vouches for nothing; C looked and did not see it → vouches, seen-or-not |
| 12 | Simultaneous deadlines, mixed windows | A sights @0 (W=300 → deadline 300); B sights @50 (W=250 → deadline 300); A healthy, publishing after 50 | `not_home` @300 | L=50 (max at) and the vouch set are evaluated once; no single "expiring sighting" to pick |

**Persistent mode (report-governed)** — `window = PERSISTENT`; the verdict moves only when the
integration publishes (or calls `reevaluate`), never on a clock, and `failure` has no
observable effect. "Lists" means the sightseer's latest report includes the device:

| # | Case | Setup | Verdict | Why |
|---|---|---|---|---|
| 1 | Listed → home | A's latest report lists the device | `home` | Any sightseer of the zone lists it → home |
| 2 | Omitted by all → not_home at once | A is the only sightseer; A's next report omits the device | `not_home` immediately | No sightseer lists it anymore; there is no window to wait out |
| 3 | Union: one lists, one omits | A lists the device, B omits it | `home` | The zone is the union of its sightseers' latest reports; B's omission does not drop it while A lists |
| 4 | Failed poll has no effect | A lists the device; A's next poll fails (`failure`) | `home` (unchanged) | `failure` has no observable effect in persistent mode — the last report stands |
| 5 | Deliberate update omits | Polling disabled; a manual `update_entity` poll succeeds but omits the device | `not_home` | A deliberate poll that omits the device is the zone's evidence of absence |
| 6 | Roaming / seer hand-off | A omits the device, B lists it | `home` | B still vouches for presence; the union holds |
| 7 | Idle — no trigger, no change | A lists the device; then nothing triggers a poll — no `update_entity`, no event — so A publishes nothing | `home` (stays) | Report-governed by design: no trigger means no new report, so the device simply holds its last-known state. A max-staleness timer would re-introduce the clock into the one mode defined by not having one; whether the integration's event source has died is the integration's to detect and answer with a publish, not the module's to guess at |
| 8 | Zone entity removed | The claimed zone's entity is gone and the integration calls `reevaluate` | `unavailable`, `in_zones` empty | At evaluation the claim fails for a zone that no longer exists (§6.1); without the `reevaluate` the stale `home` stands until the next publish |

**Aggregation (per-zone union, both modes)** — the module aggregates a zone from the latest
report of **each** of its sightseers; a device leaves home only when *no* sightseer of its
zone vouches for it, so one sightseer's view is never mistaken for the zone's:

| # | Case | Setup | Verdict | Why |
|---|---|---|---|---|
| 1 | Multi-router union, polling-enabled | One zone; A sights the device @0, B sights @100 (both W=300) | `home` until @400 | At @300 A's expires but B's @100 is still fresh; the union holds while any sighting is fresh |
| 2 | Multi-router union, persistent | One zone; A's latest report lists the device, B's omits it | `home` | Union across the zone's latest reports; A lists → home |
| 3 | Drop by one, list by another | Same zone; A omits the device, B lists it | `home`, not absent | A device dropped by one router but still listed by another is home — the union, not one seer's view |
| 4 | Roaming between sightseers | Device sighted by A @0, then by B @50 as A ages toward expiry | `home` throughout | B's fresh sighting holds it home; the reported zone and seer follow the latest sighting |
| 5 | Leaves home only when none vouches | A is the zone's only sightseer; A sights @0, then only omits | tie-break fires @300 | Aggregation leaves home only when no sightseer vouches; at @300 the union is empty, so the tie-break (table above) resolves `not_home`/`unavailable` |
| 6 | Two zones: reported zone follows the latest | Device sighted in zone1 @0, then zone2 @50 | reported zone = zone2 | One verdict per device; `in_zones` = the claimed zone + enclosing zones, following the latest fresh sighting |

**Callback seams** (the module's only calls into the integration; both are injected at
construction, above): `on_tracked_device_transfer(tracked_device_id,
old, new)` — `old`/`new` are config-entry ids (`None` = create/release); the integration
decides whether a tracked-device transfer is needed when the reported entry changes
(ownership, below);
`is_referenced(tracked_device_id) -> bool` — the integration's half of the eviction
predicate: a record is dropped at re-evaluation only when **all three** hold — its latest
sighting has lapsed, it has no subscriber (both module-internal; only the module can see
them), and `is_referenced` returns `False` (the integration's half: the entity-registry
entry and any hand-off in flight, which the module cannot see). That is record-level disposal; *within* a record that survives, §6.1's retention bound keeps its sightings bounded (lapsed non-latest ones pruned at each re-evaluation). **Delivery is by callback, not bus event:** verdicts reach entities only through `subscribe` (§6.4); the module fires no integration-wide callback and no bus event. The seams are injected at
construction and called synchronously with re-adjudication — deliver to subscribers, then
re-arm the module's own timer, in that order — because ordering is load-bearing (the re-arm
must not race a verdict delivery). **Lifecycle:** `withdraw_entry` retires
everything one entry registered — its sightseers stop reporting — and re-evaluates the
devices they saw (the devices fall back to the remaining sightseers of their zones, or to
`not_home`/`unavailable` if none remain; a zone shared with another entry survives);
`forget_entry` retires them permanently; re-registering an entry under a new `zone_id`
retires its previous registration automatically — no explicit `withdraw_entry` first (the
§9 rebind case); `seed_devices` lets an integration declare devices it already
tracks so a verdict exists before the first poll.

**Ownership is a hint, not a directive — and the module manages no registry.** The entry
behind a device's current claim is `reporter.config_entry_id` (§6.5) — a fact the module
reports, not a decision it makes. `on_tracked_device_transfer(tracked_device_id, old, new)`
is a notification that this entry changed — it announces a *potential* transfer; whether one
happens is the integration's decision, never a policy the module sets. `old` and `new` are
**config-entry ids** (the same `entry_id` you publish with, and `reporter.config_entry_id`),
`None` meaning none — `old=None` is a first sighting (create), `new=None` is every sighting
retired (withdraw/forget left none; release). The module tracks the last entry it reported
per device and fires **when it changes** — one event per change, not per re-evaluation. It never touches your entity or
device registry, and cannot see registry state, hand-offs, or which entries are loaded;
whether to re-parent, stand up, or release is entirely the integration's call, and it may
decline. ubus re-parents, layering a cold-start registry fallback, a survivor preference and
a refusal to move to an unloaded entry (`engine.py:929-957`, `:584-591`, `:918-921`); another
integration keeps its entities parked in their original entry and simply ignores the
notification. A decline does not loop: the module fires on change of the *reported entry*,
not on change of *agreement*, and the integration can read `reporter.config_entry_id` (or
`get_verdict`) whenever it likes.

**Relation to the ubus engine.** The rules are a simplification of ubus `engine.py`'s
adjudication half (`_merge_active`, `_claim`, `_decide`, `_hostname`, `_evict_records`), not a
verbatim port: the scoped veto, the absence `Attestation`, the witness deadline and the
`complete` flag are all dropped. `not_home` and `unavailable` fall out directly from sighting
expiry (polling-enabled) or report omission (persistent), which is what lets an integration
own its `consider_home` validation end to end (§6.3).

**Time-driven re-evaluation.** In polling-enabled mode a verdict must change with no new
data: a sighting ages out of its `window`. The module records each sighting's `at + window`
deadline and **arms its own one-shot timer** at the earliest pending one; on fire it
re-adjudicates at the current time, delivers the changed verdicts to their subscribers, and
re-arms. The integration is not in this loop — it never arms a timer and never hears a
deadline change; `earliest_deadline` is the module's own clock query, kept readable for
tests. Fire-time and arrival-time evaluation run the same lapse code, so the timer and
event paths cannot drift apart, and `publish` re-adjudicates on every arrival — arrival is an
evaluation point. A persistent-mode zone arms no timer: nothing in it expires on the clock,
and its verdicts move only on a new `publish` or `failure`.

`homeassistant.update_entity` — served by the integration's `async_update` — requests a fresh
poll round, and presence moves when that round completes and publishes. In polling-enabled
mode the poll re-adjudicates against a clock that may have advanced arbitrarily, which is how
a stale sighting's lapse lands; in persistent mode a successful poll re-lists or drops the
device, which is how a polling-disabled zone still updates on demand — a deliberate poll that
omits the device is its evidence of absence (ubus `DESIGN.md` R6 :168-171, R7 :173-175;
`device_tracker.py:447-460` is submit-only — the request returns at once, the answers publish
when they land). Renames are a separate, integration-owned seam: a non-home verdict embeds the
zone's friendly name, and with polling disabled no next poll would refresh it, so the
integration listens for zone-entity changes and calls the module's re-evaluation entry itself —
ubus wires this with a zone-entity bus listener and a per-entry zone tracker
(`__init__.py:85-101`, `:645-657`) on top of `engine.async_reevaluate` (`engine.py:617-628`).
The module has no zone-change callback of its own.

### 6.3 The `consider_home` window — declared by the integration, applied by the module

The module does not own the `consider_home` option surface, and there is no standard schema for
it to own. Each integration keeps its own schema, default, floor, ceiling and poll interval —
the seven status-quo integrations already validate `consider_home` their own way (ping and
netgear a bare `int`; fritz, asuswrt and vodafone_station `Clamp(0, 900)`; nmap_tracker
`Range(1, 21600)` against a user-configurable 10–3600 s scan interval; keenetic_ndms2 its own
constants) — and the module never re-validates, floors or ceilings what it is handed. The
component's two constants stay exactly as they are, as exported vocabulary an integration may
import for its own default, not a contract it must enforce:

```python
# device_tracker/const.py — both already exist (:84-85, exported) and stay unchanged:
CONF_CONSIDER_HOME = "consider_home"
DEFAULT_CONSIDER_HOME = timedelta(seconds=180)
```

The integration's only obligation is to declare, on each `publish`, the effective window it
computed for that poll: a `timedelta` when polling is enabled, or `PERSISTENT` when polling is
disabled (§6.2). How it derives that value — its option, its floor, its poll interval, a
seconds-to-`timedelta` conversion — is the integration's configuration domain; the module stores
and applies the declared window verbatim. Adoption therefore changes no stored option and
retires no validation: an integration that adopts keeps its schema exactly as it is.

**Applying a changed window.** A window change takes effect from the next `publish`: every
sighting is judged by the deadline computed when it was stamped, so sightings already
recorded keep their deadline, and there is no `set_window` to call. The integration's
existing live-apply listener (ubus's `_async_update_listener`, `__init__.py:519-535`) maps
onto this unchanged — it just makes the next publish carry the new window.

**What this means for ubus.** ubus keeps `MIN_CONSIDER_HOME = 2 * POLL_INTERVAL` (`const.py:34`)
as its own floor and its own options schema. It deletes only the duplicated constant
definitions (`ubus/const.py:31-32`, which redefine what `device_tracker/const.py:84-85` already
exports) and maps polling-disabled to `PERSISTENT` rather than `None`. Option *labels* stay
per-integration in `strings.json`.

### 6.4 The entity base — `PresenceScannerEntity`

The Core-side surface any scanner integration gets: a supported `ScannerEntity` extension
whose state, `in_zones`, `reporter`, availability, and the sighting's attributes come
from a verdict, replacing the manual wiring every consumer otherwise re-derives.

```python
class PresenceScannerEntity(ScannerEntity):
    """Scanner whose state, in_zones, reporter, availability and sighting
    attributes come from a verdict."""

    async def async_added_to_hass(self) -> None:
        # subscribe bootstraps: the entity reports the current verdict at once
        self._unsub = self._presence.subscribe(self._tracked_device_id, self._handle_verdict)

    # _handle_verdict -> store the verdict, then async_write_ha_state():
    #     the write is what moves the entity; the state machine stamps
    #     last_changed / last_updated / last_reported on it (core.py:1937-1954)
    # state        -> verdict.state or STATE_UNKNOWN
    # state_attributes -> _dynamic_attributes() = verdict.in_zones + `reporter`
    #                     + verdict.attributes, consulted BEFORE the super() fold
    #                     (entity.py:530) and the is_connected early return, so
    #                     persisted attributes render on not_home and
    #                     base-rendered keys win where the base has a value
    # available    -> super().available and verdict.available
    # is_connected -> verdict.available and verdict.state not in (None, STATE_NOT_HOME)
    # ip / host_name -> verdict-driven identity: a verdict carrying `ip` /
    #                   `host_name` overwrites the entity's _attr_ip_address /
    #                   _attr_hostname (plain-property overrides), which
    #                   ScannerEntity then renders; _dynamic_attributes() excludes
    #                   those two keys so each renders once, from the property
    # mac / unique_id -> fixed at creation — hardware identity, not verdict-driven
```

This is exactly what `UbusScannerEntity` (`ubus/device_tracker.py:298-460`) wires by hand:
subscribe on `async_added_to_hass` (`:407`), `_handle_verdict` (`:431`), the `state` /
`available` / `hostname` / `is_connected` overrides (`:347-377`), the dynamic `state_attributes`
(`:398`), and the write itself: `_handle_verdict` ends with `self.async_write_ha_state()`
(`:445`) — and the state machine stamps `last_changed` / `last_updated` / `last_reported`
on that write (`core.py:1937-1954`, `:2003-2004`), so no object in the model manages them.

**Instantiation and identity stay with the integration.** The module never touches entity
identity: verdicts are handed back to the integration, and the integration is the facet
responsible for maintaining entities and therefore entity ids. Each integration creates
its entities its own way — standard `async_add_entities`, or a controller as ubus does —
and maps its `tracked_device_id` to `unique_id` and device info per its own kind:
MAC-keyed defaults for ubus (`ScannerEntity.unique_id` is the MAC, `entity.py:592-596`;
the default device info is built from the MAC connection, `:619-645`), the scan target for
a ping-style integration, the adapter for a Bluetooth one. `PresenceScannerEntity` assumes
nothing about that mapping; it renders the verdict for the `tracked_device_id` it was
constructed with.

**Verdict-driven identity attributes.** Three sighting keys are not free-form: `ip`, `mac`
and `host_name` (`const.py:73-75`) are the entity's own state attributes, rendered from
properties rather than from the attribute dict. The rule: **`ip` and `host_name` are
verdict-driven; `mac` is fixed at creation.** A verdict attribute keyed `ip` or `host_name`
overwrites the entity's identity: `PresenceScannerEntity` pulls those keys out of the
verdict *before* `_dynamic_attributes()` builds its dict and writes them to
`_attr_ip_address` / `_attr_hostname` on the instance, which `ScannerEntity` then renders —
`state_attributes` adds them from the properties last (`entity.py:677-688`), so each
renders once, from the property, and the property value wins any collision. Every other
key rides through the `_dynamic_attributes()` dict untouched.

The overwrite works because `PresenceScannerEntity` redefines `ip_address` and `hostname`
as plain `@property` returning `self._attr_ip_address` / `self._attr_hostname`, in place of
the base's `cached_property` (`entity.py:577-590`): a cached value pinned on first read
would never surface a later verdict write, and plain properties need no cache-clearing
bookkeeping. nmap_tracker establishes the pattern — all three redeclared plain
(`nmap_tracker/device_tracker.py:117-135`).

`mac` stays creation-fixed because MAC is hardware identity: `ScannerEntity.unique_id`
returns `mac_address` (`entity.py:592-596`), and network scanners key the device registry
on the MAC connection (luci `device_tracker.py:153-157`, meraki `:204`, `:220`; asuswrt,
unifi_direct, nmap_tracker and swisscom the same). A device's MAC does not change between
sightings — there is nothing for a verdict to update — while `ip` (DHCP reassignment) and
`host_name` genuinely change. Keeping `_attr_mac_address` untouched also keeps `unique_id`
stable, since it reads through to `mac_address`. Trackers with no MAC at all (ping keys on
the config entry, `ping/device_tracker.py:67-69`) simply have nothing fixed; the model
degrades gracefully.

**Naming standardizes on the state-attribute name.** The verdict key is `host_name`, not
`hostname`. ubus, once it adopts the module, dual-sends: `host_name` is the standardized
key that drives the overwrite, and `hostname` is preserved unchanged because existing
readers of the ubus attribute depend on it — dropping it would break compat. `hostname` is
not otherwise special: it rides through `_dynamic_attributes()` as an ordinary free-form
attribute.

**A non-MAC identity is an override away.** `ScannerEntity.unique_id` returns the MAC, so
`_attr_unique_id` is dead weight on a plain scanner. An integration whose identity is not a
MAC overrides the `unique_id` property to return its own `_attr_unique_id` — luci sets
`_attr_unique_id = f"{entry_id}_{mac}"` in `__init__` and returns it from the override
(`luci/device_tracker.py:153`, `:167-171`); nmap does the same shape, returning its own
`_mac_address` (`nmap_tracker/device_tracker.py:111-115`). Timing is set by
`async_add_entities`: the platform reads `entity.unique_id` during the add, to look the
`entity_id` up in the registry and reject duplicates (`entity_platform.py:1049-1066`), so
the override and its value must be in place by then — `__init__`, or
`async_prepare_to_add_to_hass`, which runs just before registration
(`entity_platform.py:922`).

**From verdict to entity, end to end.** The path a not-yet-existing device takes to its
first render: the module renders the verdict inside `publish` — arrival is an evaluation
point (§6.2); its only outward signal for a new device is `on_tracked_device_transfer`'s
`old=None` case, "first sighting (create)" (§6.2); and the entity's first render comes from
the `subscribe` bootstrap, so it appears exactly as the verdict dictates:

```mermaid
sequenceDiagram
    autonumber
    participant Poll as Integration poller
    participant MP as MergedPresence (module)
    participant Ctrl as Integration controller
    participant Plat as EntityPlatform (Core)
    participant Ent as PresenceScannerEntity
    participant SM as State machine (Core)

    rect rgb(232, 240, 254)
    Note over Poll: poll round completes (or homeassistant.update_entity -> async_update)
    Poll->>MP: publish(entry_id, zone_id, sightseer, at, window, sightings)
    activate MP
    Note over MP: record sighting - arrival is an evaluation point<br/>re-adjudicate, render PresenceVerdict
    Note over MP: deliver changed verdicts to subscribers<br/>new device has none: the verdict waits in module state
    MP->>Ctrl: on_tracked_device_transfer(tracked_device_id, old=None, new=entry_id)
    Note over Ctrl: old=None = first sighting (create)
    MP->>MP: re-arm own one-shot timer (after delivery, in that order)
    deactivate MP
    end

    rect rgb(235, 246, 235)
    Note over Ctrl: hint, not directive: integration may decline,<br/>or create from its own poll knowledge
    Ctrl->>Ent: construct with tracked_device_id (+ unique_id / device_info)
    Ctrl->>Plat: async_add_entities([entity])
    activate Plat
    Plat->>Ent: add_to_platform_start()
    Plat->>Ent: async_prepare_to_add_to_hass() - device info
    Note over Plat: read entity.unique_id, registry lookup,<br/>reject duplicates, reserve entity_id
    Plat->>SM: states.async_reserve(entity_id)
    Plat->>Ent: add_to_platform_finish() -> async_added_to_hass()
    end

    rect rgb(254, 246, 230)
    activate Ent
    Ent->>MP: subscribe(tracked_device_id, _handle_verdict)
    MP-->>Ent: bootstrap - current verdict delivered at once
    Ent->>Ent: _handle_verdict: ip / host_name keys overwrite<br/>_attr_ip_address / _attr_hostname (plain properties)
    Ent->>SM: async_write_ha_state() - first render of the verdict
    Note over SM: attributes: _dynamic_attributes() first,<br/>ip/mac/host_name from properties last;<br/>stamp last_changed / last_updated / last_reported
    Ent->>SM: async_write_ha_state() - platform's own write, same verdict (idempotent)
    deactivate Ent
    deactivate Plat
    end
```

The entity never computes the verdict: the bootstrap delivers the module's current verdict
into `_handle_verdict`, and the platform's closing `async_write_ha_state()`
(`entity.py:1493`) writes that same verdict again. A device already known at cold start
skips the announcement — `seed_devices` (§6.2) gives it a verdict before the first poll, and
the integration stands its entity up from its own registry knowledge; or the integration
creates straight from the poll result that fed `publish`. Discovery is integration-owned
either way. Anchors: the addition path is `entity_platform.py:745 → :905 → :922 → :980,
:1049-1066 → :960`; the lifecycle is `entity.py:1488-1493`.

**The extension point — `_dynamic_attributes()` — and why it is the riskiest change here.**
`BaseScannerEntity.state_attributes` is `@final` (`entity.py:524`). Core does not treat that
as absolute: in-tree `ScannerEntity` redeclares it with `@final # type: ignore[misc]`, and a
reservation comment names it the intentional in-tree extender while binding `@final` against
*external* subclasses (`entity.py:671-674`). ubus sits outside the component with no
sanctioned path and no supported alternative, and makes the same redeclaration
(`ubus/device_tracker.py:395`). That is the only move an external subclass has until the base
grows a supported extension point — which is why ubus `DESIGN.md` §3.2 already calls one
"a Core change worth proposing." This design proposes it, scoped tightly:

- **`_dynamic_attributes()` — the assembly contract.** `BaseScannerEntity` gains one
  overridable method, `_dynamic_attributes() -> dict | None`, defaulting to `None`. The base
  consults it in `state_attributes` **before** the `super().state_attributes` fold
  (`entity.py:530`) — that placement is where the precedence lives: the fold is also before
  the `is_connected` early return (`:532-533`), so "before the early return" alone does not
  pin it.
  `None` → today's path runs exactly as-is — skeleton init, fold, early return and static
  `associated_zone` derivation (`:535-547`) all included; a dict → the base starts
  from it, folds `super().state_attributes` on top, and returns, skipping the early return
  and the static derivation. **Before, not after:** `verdict.attributes` persist
  through aging (§6.5), and the early return would otherwise suppress them on every
  `not_home` verdict; the not-home dict `_dynamic_attributes()` returns is explicit —
  `in_zones` empty, `reporter` omitted, attributes present. The dict carries `in_zones`, `reporter` (§6.5) and the
  verdict's `attributes` entries; "the state's zone" is not a key, being recoverable from
  `in_zones[0]` and the state itself. **Precedence: a base-rendered key wins where the base
  has a value.** The fold is `BaseTrackerEntity.state_attributes` (`:127-136`):
  `source_type` unconditionally (`:129-131`; `ScannerEntity` pins `SourceType.ROUTER`,
  `:575`), `battery_level` only when the entity has one (`:133-134`). Folded on top of the
  dict it overwrites those keys where it renders a value, and a dict value survives only
  where the base rendered nothing — a sighting attribute named `source_type` or
  `battery_level` is a reserved key: the base's value wins and the dict's is dropped.
  **`in_zones` is the explicit exception, verdict-owned:** the fold carries no `IN_ZONES`,
  the `[]` at `:529` is a placeholder init, and the static derivation is skipped, so the
  dict's zone list is what renders. `ScannerEntity`'s conditional ip/mac/host_name additions
  (`:679-686`) stay last, so a property-rendered identity always outranks a same-named dict
  key — the backstop keeping creation-fixed `mac` authoritative where the entity has one.
  The base trusts everything else, and the default `None` keeps every current subclass
  byte-identical.
- **Zero behavior change for existing subclasses.** The default `None` means every current
  `ScannerEntity` subclass — none of which define `_dynamic_attributes()` — assembles
  attributes exactly as today. The method is purely additive; it cannot regress an existing
  integration.
- **It respects the `@final` intent.** The reservation stays; the method is an *in-tree,
  Core-sanctioned* extension point the base itself consults. The difference from a
  redeclared `state_attributes` — what `@final` was written to prevent — is that a
  redeclaration *discards* the base assembly while `_dynamic_attributes()` *preserves* it:
  the base still merges (skeleton → `_dynamic_attributes()`'s dict → `ScannerEntity`'s
  conditional additions last), still owns
  the not-home path, still stamps. An override shapes one entity's attributes within a
  contract the base still executes; the blast radius is one entity, and the assembly
  contract survives. What a redeclaration cannot offer and the warning supplies: an
  adoption guarantee. ubus's `type: ignore[misc]` redeclaration then becomes unnecessary:
  `PresenceScannerEntity` implements `_dynamic_attributes()` and the base assembles
  attributes normally.
- **In-tree-only, enforced by a definition-time warning.** `_dynamic_attributes()` is
  intended for in-tree Core consumers (`PresenceScannerEntity` first). Enforcement follows the pattern
  `BaseTrackerEntity` already uses twice in the same file: `BaseScannerEntity` gains an
  `__init_subclass__` that checks whether a subclass defines `_dynamic_attributes`, and when
  the subclass's module is not under `homeassistant.components.*` logs a warning — the method
  is unsupported outside Core and its contract may change without notice — with
  `async_suggest_report_issue` attached (`entity.py:85-106`, `:177-198`). In-tree consumers
  pass silently; an external subclass is flagged the moment its class is defined, before it
  can build a dependency on the shape. A warning is not a wall — a determined HACS
  integration can still override — but this is Core's deprecation culture (warn now,
  `breaks_in_ha_version` later if adoption demands), and it answers the de-facto-public-API
  concern: the method never quietly becomes API the Core can never change.
- **Why an extension point rather than another in-tree redeclaration.** `PresenceScannerEntity` is
  in-tree, so it *could* redeclare `state_attributes` the way `ScannerEntity` does — but a
  redeclaration retires only half the reach-in. Overwriting `IN_ZONES` after `super()`
  leaves the static-zone option read (`_async_read_entity_options`, `entity.py:429`)
  tracking a zone the verdict now owns, and its missing-zone repair firing; ubus today
  needs a second override — a no-op of that private method
  (`ubus/device_tracker.py:379-389`) — to suppress both. The reservation names
  `ScannerEntity`, not "any in-tree subclass," as the extender (`entity.py:671-673`),
  so a redeclaring `PresenceScannerEntity` would widen the sanction by editing Core's
  comment, while consulting `_dynamic_attributes()` makes the extension point explicit,
  keeps assembly in the base's hands, and adds no `type: ignore`. ubus `DESIGN.md` §3.2 already draws the
  line: the redeclaration is a deliberate stopgap ("ubus stacks the redeclaration rather
  than fork the attribute logic") and the supported extension point "the clean fix."
- **`associated_zone` goes inert for Core consumers.** `PresenceScannerEntity` no-ops the
  base's option read (`entity.py:429`) — the same no-op ubus uses today
  (`ubus/device_tracker.py:379-389`) — suppressing the static option read and its
  missing-zone repair, because the module — not a static per-entity option — names the zone.
  What `_dynamic_attributes()` removes is the risky part: the `@final` redeclaration with
  its
  `type: ignore`, not the no-op.

Device info and naming, and `async_update`, stay with the integration's subclass. The
assembly contract is fixed above; `_dynamic_attributes` is the working name, renameable at
review without contract churn.

### 6.5 Provenance — where a presence claim came from

A presence verdict is a claim, and claims have provenance: *which config entry — and so
which integration — and which reporting device* produced the sighting the verdict rests on.
ubus surfaces this as a flat `source` attribute (the router whose association list last
listed the device); the shared module exposes a structured `reporter` instead. The name is
deliberate:
Person already publishes a `source` attribute — the `entity_id` of the tracker that decided
the person's state (`person/entity.py:230`, surfaced at `:270-271`) — and device_tracker
feeds person, so the scanner attribute must not reuse that name for a different meaning.

**The reporter is a two-field record** (§6.1): `config_entry_id` (the config entry doing the
tracking) and `reporting_device` (the sightseer's opaque id). Both ride in on every publish
(§6.2) — the `entry_id` and `sightseer` arguments — so the module fills them without help.
`reporting_device` is the integration-defined part — the `sightseer` id declared on every
publish (§6.2): an opaque string whose only real meaning is known by the integration
itself. The module never interprets it. By convention it is the address (host/port/url) of
the reporting device — a router address in ubus, an adapter in a Bluetooth tracker, a
target in a ping integration — but any stable unique string qualifies. One contract comes
with the string: the module expects it to stay the same across every sighting and failure
report originating from the same sightseer — the module matches a `failure` against that
sightseer's publishes by this id, so a string that drifts orphans the health signal and
splits the sightseer's history in two.

**The integration is not stored — it is derivable.** A config entry's `domain` is its
integration, fixed for the entry's lifetime, and any template resolves it with
`config_entry_attr(config_entry_id, 'domain')`
(`helpers/template/extensions/config_entries.py`). The reporter names the claimant through
the entry; the integration is one resolution away, not a duplicated string. (If the entry is
removed, the id dangles the same way any `config_entry_id` does.)

**Why `config_entry_id` stays — even though it looks redundant with the entity's own
entry.** The entry an entity belongs to is not a reliable proxy for the claim's entry:
registry-driven re-parenting moves tracked entities and their devices between config
entries — ubus's dedupe and hand-off do exactly this (`transfer_registry_records`
re-parents an entry's trackers and their devices to a survivor,
`ubus/__init__.py:162-182`; a hand-off in flight moves the record,
`ubus/engine.py:131`, `:375-397`) — so the entity a reader infers from may not be the
one whose claim is active. The reporter is the only self-describing surface that answers
*whose claim is this*, and the entry is the ownership model's own unit: the claim names it
(`reporter.config_entry_id`), `on_tracked_device_transfer` fires with entry ids,
withdraw/forget are entry-keyed. An automation watching for a device's transfer reads the
new claim straight off `reporter.config_entry_id`.

**The reporter follows the claim, not the registry.** The `reporter` attribute and the
registry's ownership of an entity are two surfaces that track the same sighting but update
at different times, by different hands. The reporter renders from `verdict.reporter` — the
active sighting's provenance — so it flips the instant a new sighting produces a new verdict,
before and independent of any hand-off. The registry's `config_entry_id` is moved by the
integration: `on_tracked_device_transfer` (§6.2) fires when the reported entry changes,
and the integration re-parents the entity/device. The two converge because both derive from the same
sighting — the reporter first (verdict delivery), the registry second (hand-off execution) —
and a hand-off never touches the reporter attribute. A re-parent is the registry catching up
to a claim the reporter already carries; if the integration declines the move, the divergence
is permanent and the reporter is the only surface that names the claim.

**The wire format is the record itself — nested, one key, not flattened.** The attribute
renders the TypedDict verbatim; the module does not decompose it into `reporter_*` keys:

```python
# state: home — the claim is fresh:
attributes = {
    "in_zones": ["zone.home"],
    "reporter": {
        "config_entry_id": "01JQXY7Z9...",
        "reporting_device": "192.168.1.1:80",
    },
}
# state: not_home — the claim is gone, but the entity is still available, so this renders:
attributes = {"in_zones": []}          # no "reporter" key; the last sighting's attributes persist
# state: unavailable — available=False, so Core renders STATE_UNAVAILABLE and strips
# attributes: none of this reaches the state machine until the device is available again
```

Nested because the lifecycle guarantee below is all-or-nothing: one key makes that
structural — clearing is omitting one key, not three, and a half-cleared reporter cannot
exist. The spelling is fixed by the type, not by convention. Structured attribute values
are established Core practice — `in_zones` is a list on this very surface, and weather's
`forecast` nests per-entry dicts (`weather/const.py:53-55` defines the entry keys). If
review objects to a dict-valued attribute, flattening to `reporter_*` keys is a
wire-level change; the typed record stays.

**Provenance lives on the sighting, not on the verdict's state.** Every fresh claim traces
to a recorded sighting, which the module stamps with the context of the publish that produced
it: `entry_id` + `zone_id` + `sightseer` (who, where), `at` (when), plus the per-sighting
`attributes` (whatever the integration tied to the sighting — host_name, last-reachable,
reason). The
verdict exposes the assembled `reporter` (`PresenceVerdict.reporter`); the zone is already
recoverable from `in_zones` (which leads with the claimed zone); the module tracks the rest.

**What the module guarantees is the lifecycle.** The shape is fixed, but the contract that
makes it generic is the guarantee:

- `verdict.reporter` names the reporter responsible for the device's **current fresh claim**
  — the active sighting's entry and reporting device.
- It is **cleared when the claim ages out**: a `not_home` or `unavailable` verdict carries
  `reporter = None` (`PresenceScannerEntity` omits the attribute), because absence is not
  attributable to a
  single seer. Provenance is never stale.
- **Attributes persist; only provenance clears.** `verdict.attributes` carry the last
  sighting's data through aging, and a `not_home` verdict still renders them, because what
  the last sighting knew does not become unknown when the claim ends. A newer sighting
  supersedes them. `unavailable` is the one state the wire cannot show: it is
  `available=False`, and Core strips attributes from unavailable entities
  (`helpers/entity.py:1163`), so it renders bare `STATE_UNAVAILABLE`. The verdict still
  carries the attributes and they re-render the moment the device is available again — not
  lost, only not surfaced while unavailable.
- The zone of the claim is always recoverable from `in_zones`.

**The entity base renders it.** `PresenceScannerEntity` (§6.4) carries `verdict.reporter`
and `verdict.attributes` in the dict `_dynamic_attributes()` returns (the `ip` /
`host_name` identity keys excepted — §6.4), which the base merges into
`state_attributes` — surfacing as the `reporter` attribute and the sighting's own entries.
Device naming stays integration-side: `PresenceScannerEntity` writes no entity or device
name — but a verdict's `host_name` key drives the `hostname` property and the fallback
naming that reads it (§6.4). The default attribute surface stays minimal (`reporter` + zone via
`in_zones` + the sighting's attributes), which is what keeps the module
integration-agnostic.

**Why a fixed envelope rather than pure opacity.** Provenance could have been a single
opaque label, on the grounds that "who saw this" means different things per integration.
The two-field record keeps that flexibility where it belongs — `reporting_device` stays
integration-defined and uninterpreted — while giving the module-known fact (`config_entry_id`)
a stable, typed home. The module provides the *envelope* and the
*lifecycle guarantee*; each integration provides the *content* of `reporting_device`. That
is the same division the module already applies to `tracked_device_id` (§6.1), applied to
provenance — and `verdict.attributes` extends the same division to device data: the module
carries and renders integration-defined per-sighting content without interpreting a key of
it.

---

## 7. Migration and safety

**Relationship to the open ubus PR (#199757).** This design is independent of #199757's
landing as a *proposal* — it asks Core for a module. The intended sequence is two steps:
this module + `PresenceScannerEntity` lands in Core (step 1);
**#199757 is rebased onto the module and lands
as its first consumer** (step 2) — the proposal author is committed to the rebase, and the
PR's in-engine adjudication is replaced by `MergedPresence` rather than landing first as a
bridge version. The API therefore does not sit without a consumer: the rebase follows
immediately, in the same release cycle, and the migration table below is the rebase's diff.
Step 1 is not blocked by #199757; #199757's landing is blocked by step 1 alone.

**ubus first, as proof.** The module lands with **ubus on `dev` unchanged**; the rebase
of #199757 is the migration, and its file-level diff is:

| ubus file | Change |
|---|---|
| `engine.py` | shrinks to glue: zones with controllers, hand-off, `transfer_client_device`, registry seeding, the eviction predicate; delegates adjudication to `MergedPresence`. Its `SIGNAL_CLIENTS_UPDATED` bus event is vestigial — no listener consumes it and verdicts reach entities via `subscribe` — so it goes |
| `coordinator.py` | builds each successful poll's `publish` call (sightings, end-of-poll timestamp, declared window) and calls `presence.failure` on a failed poll; it arms no expiry timer — the module owns the clock |
| `device_tracker.py` | `UbusScannerEntity` subclasses `PresenceScannerEntity`; the `@final` redeclaration and manual subscribe go away; the flat `source` attribute becomes the structured `reporter` (§6.5) — ubus is unlanded, so nothing shipped depends on `source` |
| `const.py` | delete the duplicated option constants; `MIN_CONSIDER_HOME` stays |
| `config_flow.py` | unchanged — keeps its own schema with the `MIN_CONSIDER_HOME` floor; maps polling-disabled to `PERSISTENT` at publish time |
| `__init__.py` | engine bootstrap shape unchanged (`hass.data[DOMAIN]` holds the ubus glue, which holds the `MergedPresence`) |

**The second consumer is a recipe, not a rewrite.** Any scanner integration gets
`consider_home` by: creating a `MergedPresence` in `hass.data[<domain>]`; registering a zone
per entry; calling `publish` after each successful poll with its sightings, the end-of-poll
timestamp and its declared window — or `PERSISTENT` when polling is disabled — and
`failure` when a poll fails; and using
`PresenceScannerEntity`. In polling-enabled mode the module arms its own expiry timer, so
there is nothing for the integration to arm. **The degenerate case reproduces
legacy `consider_home`** — one zone, one sightseer, finite `consider_home` reduces to
"home until the window elapses, then `not_home`" — platform-level grace; legacy's per-device
and per-call tiers are deferred (§10) — so
the grace-period behavior falls out as a special case, not a parallel implementation. A
worked single-target mapping (ping-style) is in `IMPLEMENTORS.md` §5.

**Nothing is ripped out first.** The legacy YAML path (`legacy.py`) keeps working untouched;
unifying it onto the module is a possible follow-up, not a precondition (§10).

---

## 8. What Core takes on

Asking Core for a capability is also asking Core to own it. The cost, stated plainly so
the agreement is honest:

- **Code ownership.** The presence module lands in `device_tracker` (owned by its
  codeowners). It becomes an installed Core surface with the maintenance that implies —
  bug fixes, dependency bumps, review of every integration that builds on it.
- **API stability.** `MergedPresence`'s public surface (register / publish / failure /
  subscribe / get_verdict / reevaluate) and the `Sighting` / `PresenceVerdict` shapes
  become Core API. Once an integration consumes them, changes are
  breaking-change-governed; the design fixes the shapes now precisely so they do not have
  to churn later. The shapes integrations consume — the two reports, the verdict, the
  seams, the `_dynamic_attributes()` assembly contract, the names — are fixed here; §10
  records deferred
  features, not load-bearing shapes.
- **A spec'd rule set, not tribal knowledge.** The adjudication rules are subtle (the two
  presence modes, per-zone aggregation across sightseers, sightseer health and expiry
  unavailability). They ship with the rule-by-rule table (§6.2)
  and the ported test plan (§9), so a future change is
  reviewable against written behavior rather than against one integrator's memory.
- **The trade.** In exchange, Core gets a single source of truth for presence grace,
  scanner integrations stop each re-deriving it (and stop violating the §2 layer line), and
  the next presence-related feature — a per-device override, cross-integration merging —
  has a shared mechanism to build on instead of bolting onto one integration.

---

## 9. Test plan

Port ubus `DESIGN.md` §10's rule cases to integration-agnostic unit tests driving synthetic
sightings — no ubus types in the module's suite. Scale is an expectation, not a benchmark
target here: per-evaluation work stays linear in recorded sightings — bounded per device by
§6.1's retention rule (still-fresh sightings plus the latest only) — `earliest_deadline` is a
single pass over deadlines (heap-backed if it ever matters — an implementation detail,
not API), and the module's single one-shot timer per integration serves any device count:

- **Every case of the rule, polling-enabled:** a fresh sighting holding its zone through
  the seer's death; the last fresh sighting expiring to `not_home` with a healthy,
  still-publishing sightseer and to `unavailable` with a failed one (Option B); a second
  sightseer of the same zone still sighting the device holding it home (roaming); the
  never-seen and post-restart fallbacks.
- **Every case of the rule, persistent:** a device listed by any sightseer's latest report
  is home; a fresh report omitting it drops it to `not_home` immediately only when no other
  sightseer of the zone lists it; a failed poll leaves the last report standing.
- **Sightseer health:** `failure` marks the sightseer unhealthy; the next successful
  `publish` clears the mark; health is read at evaluation time, so a seer that failed after
  its last publish is unhealthy and its earlier omissions vouch for nothing however healthy
  it was when it made them; `failure` in persistent mode leaves the last report standing
  with no verdict effect.
- **Expiry tie-break (vouching by omission), the divergent histories:** the two-seer
  construct — A healthy sights @0, B sights @100 then fails @200, both W=300 — resolves
  `not_home` at @400 because A vouches (healthy, publishing after L=100), not `unavailable`;
  the same device stays `not_home` whether or not the unrelated unhealthy B is added (the
  verdict is conservative); a seer that failed then recovered and published after `L` vouches
  (`not_home`), one that failed and stayed failed and is the only candidate does not
  (`unavailable`); a single healthy seer that went silent without failing (no publish after
  `L`) vouches for nothing → `unavailable`; a seer whose last publish predates `L` cannot
  vouch for the absence as of `L`; a newly added seer that publishes omitting a device it
  never saw vouches (`not_home`); two sightings sharing the expiry instant under mixed
  windows resolve from `L` and the vouch set once, independent of which tripped the timer;
  and a single live-polling seer reduces to expired + healthy → `not_home`, expired + failed
  → `unavailable`.
- **Time-driven re-evaluation:** the module arms its own one-shot timer from the earliest
  pending sighting deadline under polling on; a persistent-mode zone arms nothing; a roaming
  device's rule follows its latest sighting's zone; on fire the module re-adjudicates,
  delivers to subscribers, and re-arms — with no integration callback; a passed deadline is
  not re-armed; `update_entity` re-lists or drops devices in a persistent zone; a rename
  refreshes a non-home verdict with polling disabled.
- **Provenance and attributes:** `verdict.reporter` names the active sighting's reporter
  and is cleared for `not_home` / `unavailable`; `verdict.attributes` persist through aging
  — rendered on a `not_home` verdict until superseded; `in_zones` leads with the claimed
  zone; a colliding attribute key renders from the base when the base has a value; the
  reporter follows the claim, not the registry — re-parenting the entity/device does not
  change it, and it flips only when a new verdict is delivered.
- **Entry lifecycle:** `withdraw_entry` re-evaluates the devices its sightseers saw against
  the remaining sightseers (a zone shared with another entry survives), `forget_entry`
  retires them permanently, a rebind retires the old zone, a restart clears the
  in-memory state.
- **Delivery:** `subscribe` bootstraps; changed verdicts are scoped; a record is dropped at
  re-evaluation only when its latest sighting has lapsed, it has no subscriber, and
  `is_referenced` returns `False` — each of the three tested, and a lapsed+unreferenced
  record **with** a subscriber survives.
- **Retention (bounded, sustained polling):** drive one device through many poll rounds well
  past its window and assert its retained sightings stay bounded — the still-fresh ones plus
  the latest-by-`at`, lapsed non-latest pruned at each re-evaluation — and that
  per-evaluation work does not grow with the round count; a fully-aged record collapses to
  `(L, attributes)`.
- **Transfer hint:** `on_tracked_device_transfer` fires when the reported entry changes — a
  first sighting (`old=None`), an entry-to-entry move, and retire-to-nothing (`new=None`); it
  fires once per change, not per re-evaluation; a declined hand-off does not re-fire; and
  the reported entry stays readable as `reporter.config_entry_id` whether or not the
  integration acted.
- **Person interaction (end-to-end):** a fresh verdict's `in_zones` drives Person's
  `latest_connected` recency; a not-home verdict's empty `in_zones` is not adopted stale.
- **Zone-entity removal:** removing the claimed zone entity mid-flight fails the claim to
  `unavailable` with `in_zones` empty (§6.1).
- **Assembly:** `_dynamic_attributes()` is consulted before the `super().state_attributes`
  fold (`entity.py:530`) and the `is_connected` early return (`:532-533`) — a not-home
  verdict still renders its persisted attributes, with `IN_ZONES` empty and no `reporter`.
  Precedence: a colliding sighting attribute renders from the base where the base has a
  value — `source_type` always (`:129-131`, `ScannerEntity` pins `SourceType.ROUTER`,
  `:575`), `battery_level` only when the entity has one (`:133-134`), and the dict's value
  survives only where the base rendered nothing; `in_zones` renders from the verdict — the
  one base key the verdict owns (the fold carries no `IN_ZONES`); `ScannerEntity`'s
  conditional ip/mac/host_name apply last (`:679-686`), outranking any same-named dict key.
- **Enforcement:** a subclass defining `_dynamic_attributes` outside
  `homeassistant.components` triggers the `__init_subclass__` warning; one under
  `homeassistant.components` does not (`entity.py:85-106` pattern).
- **Rebind:** re-registering an entry under a new zone retires its previous registration
  without an explicit withdraw.
- **Declared window:** the module applies a `timedelta` window verbatim — no floor, no
  ceiling; each sighting is judged by the deadline computed when it was stamped, so a
  republish with a changed window affects later sightings only; `PERSISTENT` means the module arms no timer.
- **`PresenceScannerEntity`:** bootstrap, state/`in_zones`/`reporter`/`available`,
  option inertness; and that
  `_dynamic_attributes()` returning `None` leaves an existing `ScannerEntity`'s
  attributes byte-identical (the zero-regression guarantee, §6.4).
- **Degenerate single-zone case** reproduces legacy `consider_home`.

---

## 10. Open questions

Recorded so the design PR does not paper over them. None blocks the design; each is a
decision for the maintainer agreement. Settled during design review, recorded so the
decisions are not re-litigated silently: `_dynamic_attributes()`'s assembly contract,
working name and pinned merge order — base-rendered keys win where the base has a value,
`in_zones` verdict-owned (§6.4), the definition-time enforcement warning (§6.4), delivery
by constructor-injected callback (§6.2), and the names — `merged_presence.py` /
`MergedPresence`, in-component (§5). What remains open:

1. **Legacy YAML unification** — routing `legacy.py`'s `consider_home` onto the module. A
   follow-up, not this PR.
2. **Per-device window overrides** and **cross-integration merging** — both deferred; the
   design keeps them possible (opaque `tracked_device_id`s, per-publish windows).
3. **Provenance richness** — whether the default attribute surface stays at `reporter` +
   zone-via-`in_zones` + the sighting's `attributes` (§6.5), or the module also exposes the
   sighting timestamp as a first-class verdict field.
4. **i18n** — option labels stay per-integration in `strings.json`.
