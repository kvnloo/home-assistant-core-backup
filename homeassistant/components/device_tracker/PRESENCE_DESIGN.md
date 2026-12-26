# Design — the shared presence core and poll scheduler in Core

**Status.** Draft design document — the seed of a design PR against Home Assistant Core.
Not implemented. This document is the specification: where it and the current code
disagree, this document is the target.

**The proposal in one paragraph.** This PR asks Core for two new capabilities that scanner
integrations cannot responsibly build for themselves. First, a **shared presence
adjudication engine**: a reusable module that merges the evidence every scanner
integration collects into one installation-wide verdict, owns `consider_home` as its
keep-home window, and exposes the result through a supported entity hook and a standard
option surface. Second, a **bounded poll scheduler**: a concurrency-capped, per-target
queue primitive in `helpers` that keeps any polling integration from overwhelming modest
hardware. Neither exists in Core today. The presence engine's behavioural target — a
device staying `home` through a brief gap rather than flapping to `not_home` — is well
understood, and the engine that implements it is already built and running against real
router data in ubus; the proposal is to land it in Core, where the `consider_home`
constants already live, as a capability every scanner integration can use.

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

**The rewrite left integrations to fend for themselves.** The 2026.8 config-entry
migration (#167308) moved scanner integrations onto `ScannerEntity`, whose state is
derived from an integration-supplied `is_connected` with **no grace**: `not is_connected`
→ `STATE_NOT_HOME` (`entity.py:503-517`). The grace period was either lost or pushed onto
each integration — and an integration that re-derives it is doing exactly what Core told
integrations not to do (§2). kristbaum, on the rewrite's successor PR: `consider_home` is
"a real lost feature, since the transitions to the new integration formats."

**The current situation, plainly.** Every config-entry scanner integration today either
flaps (no grace) or embeds a device state machine to avoid flapping (grace in the
integration). The first is broken for users; the second is what the ubus PR did — and it
is why that PR grew a ~1,000-line engine that reviewers now say does not belong in an
integration (§2, §3).

---

## 2. Why integrations cannot fix it themselves

The layer was settled before this proposal, twice over.

**State calculation is Core's, not the integration's.** MartinHjelmare closed the luci
attempt to restore `consider_home` inside an integration (#184912) with the reason on the
record: *"We don't allow calculating state in integrations that integrate devices or
services. The consider home option doesn't exist in the Luci API as I understand it but is
a virtual setting to filter the device state."* `consider_home` is not a property of the
device — no router exposes a grace setting — it is a Core-level filtering rule. Each
integration re-deriving it is duplicated, inconsistent, and on the wrong side of the line.
kristbaum's ask is the same from the maintainer side: integrations "aren't meant to do
this," so it needs "a core patch, for all integrations."

**An integration should be a thin wrapper.** Copilot's review of the ubus PR makes the
same point from the code side: the engine and `poll_queue.py` "embed a substantial device
state machine and scheduler in Core rather than keeping the integration a thin wrapper…
agree on the library boundary with maintainers before expanding this integration." The
ubus `DESIGN.md` §4 already concedes the principle — the adjudication is "Home Assistant
product logic," not protocol, so it does not belong in `aioubus` either.

So the mechanism cannot live in an integration, and it cannot live in a protocol library.
That leaves the one place Core already puts cross-integration device logic: the
`device_tracker` component, which is where the constants already are (§3).

---

## 3. Antecedents — why these capabilities are grounded, not speculative

Both features are new to Core, but neither is a guess. Four antecedents de-risk them: the
behavioural target already exists in legacy form, Core already owns the option vocabulary,
the architectural boundary is already drawn, and the engine is already built and proven
against real data.

**The legacy `consider_home` is the direct antecedent.** The mechanism in §1 is the exact
behaviour the new engine targets. The proposed core generalises it rather than replacing
it: a single scope registered as `zone.home`, complete whenever its scans succeed, reduces
to the legacy rule — `home` until the window elapses without a sighting, then `not_home`
(§8). The degenerate case reproduces the grace-period behaviour as a special case, not a
parallel implementation.

**Core already owns the vocabulary.** `CONF_CONSIDER_HOME` ("consider_home") and
`DEFAULT_CONSIDER_HOME` (180 s) live in `device_tracker/const.py:84-85` and are exported
in the component's `__all__` (`__init__.py:99,104`). The constants survived the rewrite;
only the mechanism did not. The proposal lands the mechanism in the component that already
declares the option.

**The boundary is already drawn and defended.** #184912 established that state
calculation is Core's job; ubus `DESIGN.md` §4 established that product logic lives in
Core, not in a protocol library. The proposal extends the first ruling to presence and
respects the second — it is the boundary Copilot's review asks the maintainers to confirm,
answered in the direction the maintainers already indicated.

**The mechanism is already built and proven.** The §8 rule — active sighting, `Seen(D)`,
absence attestation, scoped veto, the three state rules, the window as the single time
constant — runs today in ubus against real router data, with a rule-by-rule spec
(`ubus/DESIGN.md` §8) and a test plan (§10) that ports wholesale. This is a relocation of
working code, not a design from scratch. And `device_tracker` is already the shared surface
integrations consume (`ScannerEntity`, `AsyncSeeCallback`, the `see` service);
`helpers/debounce.py` and `helpers/ratelimit.py` are the precedent for the scheduler in
§7.

---

## 4. The proposal — two new Core capabilities

This PR asks Core for two new capabilities that integrations cannot responsibly build for
themselves (§2) and that Core does not have today. They are independent: neither imports
the other, and the integration's coordinator is the only thing that binds them, so each
can be landed on its own without a rework.

| | New capability | What it gives Core | Kind |
|---|---|---|---|
| **1** | **Presence core (`PresenceCore`)** | A reusable, evidence-based presence-adjudication engine — multi-zone merge, scoped absence attestation, `consider_home` as its keep-home window — that every scanner integration consumes through a supported entity hook and a standard option surface | HA product logic |
| **2** | **Poll scheduler (`PollQueue`)** | A bounded-concurrency, per-target scheduling primitive in `helpers` that keeps any polling integration from overwhelming modest hardware, with fair arrival-order drainage | Pure infrastructure |

**Why both belong in Core.** Capability 1 is the machinery behind the `consider_home`
grace period kristbaum asked for and that today's integrations either do without or
re-implement badly: one engine, one definition surface, one entity hook, owned by the
component that already declares the option. Capability 2 is the scheduler the review
flagged as too large to live in an integration; as a `helpers` primitive it serves any
polling integration, ubus first. Both are new to Core, both have an obvious home, and both
are already prototyped in working code — so this is a relocation and generalisation, not a
speculation.

The two are presented together because the review that prompted this design bundled them,
and because between them they are what makes the integration thin. Landing them together
or apart is the maintainers' choice; the boundary between them is clean either way.

---

## 5. Why this boundary

**Why the `device_tracker` component.** The verdict contract is device_tracker's: state is
the zone's identity, `in_zones` is Core's `DeviceTrackerEntityStateAttribute`, and
`source`/`available` are what Person's `latest_connected` keys on. The option name and
default already live in `device_tracker/const.py` and are exported. MartinHjelmare's hint
was "a central setting part of the device tracker integration." A `helpers` module would
split the mechanism (helper) from the hook (component) across two trees for no gain;
`aioubus` is ruled out by ubus `DESIGN.md` §4 (product logic, not protocol).

**Why one core per integration.** `Seen(D)`, windows, and ownership are integration-scoped,
so the core is instantiated per integration in `hass.data[<domain>]` — exactly how ubus's
`PresenceEngine` lives today. It is not installation-wide; cross-integration merging is
out of scope (§10), and `tracked_device_id`s stay opaque strings so a future merger can key on them.

**Why entry-owned value + component-central definition.** The window is a property of the
*evidence source*, not the device or the installation, and two facts fix that:

- The engine applies the window to clients with **no enabled entity** — Core's scanner
  default is born-disabled (`ScannerEntity._attr_entity_registry_enabled_default = False`,
  `entity.py:574`) and the engine still adjudicates every client — so an entity-owned
  window would be invisible exactly where it is needed.
- A roaming device's window is the zone of its **latest sighting's**, and an attestation
  carries the zone it was stamped in; the window is consulted per-sighting at evaluation
  time, before any delivery.

So the value lives with the evidence source (the config entry), the definition lives
centrally (the component), and the integration only enforces its floor and applies it live:

| Layer | Owner | Holds |
|---|---|---|
| Definition | device_tracker component | option name, canonical default, standard schema (floor as parameter, no ceiling), live-apply + inert semantics, the zoneless-attestation default window |
| Value | config entry options | the user's per-zone window, JSON-serializable |
| Enforcement | the integration | its floor (2x its own poll interval), seconds-to-timedelta conversion, live application |
| Consumption | `PresenceCore` | the effective window per zone, nothing else |

This is already how ubus behaves (`_async_update_listener`, `__init__.py:519-535`, applies
a window change live); the proposal standardises the definition surface and removes the
duplicated constants (§6).

---

## 6. The shape of it

### 6.1 Vocabulary and data model

The shared module speaks in neutral terms; ubus maps its vocabulary onto it (MAC →
`tracked_device_id`, subentry → `source_id`, router address → `source`, hostname → `label`, HA
zone entity → `zone_id`).

`tracked_device_id` is a device-unique identifier the integration supplies for each device
it tracks — a MAC address in ubus's case. It is deliberately *not* called `device_id`: in
Core that name belongs to the device registry's `DeviceEntry.id`, a different identifier
owned by a different system. The core never touches the device registry; it only carries
this opaque id through to verdicts and suggested ownership.

```python
@dataclass(frozen=True, slots=True)
class Sighting:
    zone_id: str
    entry_id: str
    source_id: str        # opaque (ubus: subentry id)
    source: str | None    # opaque label -> the `source` attribute
    time: datetime
    label: str | None     # optional metadata (ubus: hostname)

@dataclass(frozen=True, slots=True)
class ZonePresence:
    clients: Mapping[str, Mapping[str, Sighting]]  # tracked_device_id -> source -> sighting
    complete: bool                                 # the zone can vouch for absence
    witness_expires_at: datetime | None = None     # when `complete` lapses

@dataclass(frozen=True, slots=True)
class PresenceVerdict:
    state: str | None    # STATE_HOME / zone friendly name / STATE_NOT_HOME / None
    available: bool
    in_zones: list[str]  # claimed zone + enclosing zones; empty when not fresh
    source: str | None
    label: str | None
```

`Attestation` (time + zone) stays internal. **State contract** (ubus `DESIGN.md` §3.5, §8,
carried over unchanged): the claimed zone's friendly name, except the home zone which is
`STATE_HOME`; `not_home` while an attestation is within its zone's window; `unavailable`
otherwise. `in_zones` leads with the claimed zone plus its enclosing zones
(`zone.async_get_enclosing_zones`) and is **empty whenever there is no fresh sighting** —
load-bearing, because Person's `latest_connected` adopts a stale `in_zones`. A zoneless
attestation is sticky for the default window (180 s).

### 6.2 The `PresenceCore` API

```python
class PresenceCore:
    """One per integration, in hass.data[domain]. In: zone topology + ZonePresence.
    Out: verdicts, suggested owner, deadlines. Owns the §8 machinery."""

    # -- zone topology in --
    def register_zone(self, *, zone_id: str, entry_id: str, window: timedelta | None) -> None
    def withdraw_zone(self, entry_id: str) -> None   # Seen(D) veto waits for reload
    def forget_zone(self, entry_id: str) -> None     # retired from Seen(D) for good
    def set_window(self, entry_id: str, window: timedelta | None) -> None
    def publish(self, entry_id: str, presence: ZonePresence) -> None
    def seed_devices(self, entry_id: str, tracked_device_ids: Iterable[str]) -> None

    # -- verdicts out --
    def subscribe(self, tracked_device_id: str, on_verdict) -> CALLBACK_TYPE  # bootstraps
    def get_verdict(self, tracked_device_id: str) -> PresenceVerdict          # side-effect free
    def earliest_attestation_deadline(self, now: datetime) -> datetime | None
    def suggested_owner(self, tracked_device_id: str) -> str | None           # entry of latest sighting
```

**Callback seams** (the core calls into the integration): `on_ownership_move(tracked_device_id,
old, new)` — the integration executes the hand-off; `on_deadlines_changed()` — re-arm the
integration's expiry timer; `on_verdicts_changed(tracked_device_ids)` — the integration fires its
own component signal; `is_referenced(tracked_device_id) -> bool` — the integration's eviction
predicate. **Lifecycle** (ubus `DESIGN.md` §9, carried over): `withdraw` keeps the zone in
`Seen(D)` so it keeps vetoing new absence until it reloads; `forget` retires it
permanently; `Seen(D)` is RAM-only, cleared on restart; `window = None` is the inert
window of a polling-disabled zone. **The §8 rule is a direct translation** of ubus
`engine.py`'s adjudication half — `_merge_active`, `_claim`, `_veto_satisfied`, `_decide`,
`_window_of`, `_hostname`, `_evict_records` — genericized, with `ubus/DESIGN.md` §8 as the
rule-by-rule spec.

### 6.3 The `consider_home` definition surface

```python
# device_tracker/const.py — the name and default already exist (:84-85, exported)
CONF_CONSIDER_HOME = "consider_home"
DEFAULT_CONSIDER_HOME_SECONDS = 180   # canonical entry-options form: int seconds
                                      # (options are JSON-serializable; the legacy
                                      # YAML path keeps its timedelta form)

# device_tracker/presence.py
def consider_home_options_schema(*, floor_seconds: int):
    """The floor is a contract, not a constant: twice the integration's own poll
    interval, no ceiling. The integration supplies the value; the component owns
    the shape."""
    return probatio.Schema({
        probatio.Optional(
            CONF_CONSIDER_HOME, default=DEFAULT_CONSIDER_HOME_SECONDS
        ): NumberSelector(NumberSelectorConfig(
            min=floor_seconds, mode=NumberSelectorMode.BOX, unit_of_measurement="s"))
    })

def consider_home_window(options: Mapping[str, Any], *, floor_seconds: int) -> timedelta:
    """The effective window: the entry's value, at or above the floor, as a
    timedelta. The caller maps polling-disabled to None (inert)."""
    seconds = options.get(CONF_CONSIDER_HOME, DEFAULT_CONSIDER_HOME_SECONDS)
    return timedelta(seconds=max(int(seconds), floor_seconds))
```

**Reconciliation this forces on ubus** (all already true in the PR code): `ubus/const.py:31-32`
redefines the two constants `device_tracker/const.py:84-85` already exports — delete ubus's
copies; the int-seconds vs `timedelta` default mismatch resolves to int seconds for entry
options; ubus `MIN_CONSIDER_HOME = 2 * POLL_INTERVAL` (`const.py:34`) stays as ubus's floor
*value* while the component owns the *contract*; `engine.py:44-46` `DEFAULT_WINDOW` becomes
the component constant. Option *labels* stay per-integration in `strings.json`.

### 6.4 The entity hook — `PresenceScannerEntity`

The Core-side surface any scanner integration gets: a supported `ScannerEntity` extension
whose state, `in_zones`, `source`, and availability come from a verdict, replacing the
manual wiring every consumer otherwise re-derives.

```python
class PresenceScannerEntity(ScannerEntity):
    """Scanner whose state, in_zones, source and availability come from a verdict."""

    async def async_added_to_hass(self) -> None:
        # subscribe bootstraps: the entity reports the current verdict at once
        self._unsub = self._core.subscribe(self._tracked_device_id, self._handle_verdict)

    # state        -> verdict.state or STATE_UNKNOWN
    # state_attributes -> IN_ZONES = verdict.in_zones; `source` attribute
    # available    -> super().available and verdict.available
    # is_connected -> verdict.available and verdict.state not in (None, STATE_NOT_HOME)
    # hostname     -> verdict.label
```

This is exactly what `UbusScannerEntity` (`ubus/device_tracker.py:298-460`) wires by hand:
subscribe on `async_added_to_hass` (`:407`), `_handle_verdict` (`:431`), the `state` /
`available` / `is_connected` overrides (`:347-377`), the dynamic `state_attributes`
(`:398`). **The supported base hook:** `BaseScannerEntity.state_attributes` is `@final`
(`entity.py:524`), so ubus redeclares it with `@final  # type: ignore[misc]`
(`ubus/device_tracker.py:395`). ubus `DESIGN.md` §3.2 already names the clean fix — "a
supported base-class hook for a dynamic `in_zones`, a Core change worth proposing." This
design proposes it: a small overridable hook (e.g. `_dynamic_zone_attributes() -> dict |
None`, consulted by the base, defaulting to `None`) that core consumers implement instead
of redeclaring a final method. The `associated_zone` option goes inert for core consumers
(the hook no-ops the base's option read, `entity.py:429`), suppressing the missing-zone
repair, because the core — not a static per-entity option — names the zone. Device info and
naming, and `async_update`, stay with the integration's subclass.

---

## 7. The poll scheduler — a new Core primitive

`poll_queue.py` (183 lines) is a bounded-concurrency scheduler: a global cap, per-address
exclusion, a deferred FIFO in arrival order, settle-drain, and stale-outcome marking for
submits made under superseded settings. It is **already written router-agnostic** — "it
knows no routers, no presence, no coordinators, no deadlines" (`poll_queue.py:5-7`); its
`PollFunc` is an opaque zero-argument coroutine and results are `Any`. Its only
integration-specific parts are `MAX_CONCURRENT_POLLS` (`:18`) and the task-name prefix
(`:134`), both parameterizable.

**What the feature is.** A shared scheduling primitive in `helpers` — the neighbours of
`helpers/ratelimit.py` and `helpers/debounce.py` — of the form
`PollQueue(hass, *, max_concurrent, task_prefix)`. Core has no concurrency-capped,
per-target poll scheduler today; every polling integration that worries about overwhelming
modest hardware reinvents one. Landing it as a primitive gives any integration that polls a
bounded, fair, installation-wide queue, and it is what keeps ubus (and any second consumer)
a thin wrapper. The chase logic — *when* to re-submit after a skip — stays with the
integration as policy; the primitive is mechanism.

**The open design question.** Copilot's review of `poll_queue.py:183` asks to "cancel
deferred submissions when their router or entry is removed… a freed slot can start obsolete
work." That contests a deliberate choice: ubus `DESIGN.md` §4 keeps the queue
router-agnostic and lets a stale entry drain exactly once — "the waste is bounded… that is
the price of a queue that stays router-agnostic." Whichever way it is settled, the
cancellation semantics become **Core API semantics** — should a shared scheduler cancel or
prune deferred work? — and §10 records it as the decision to make.

---

## 8. Migration and safety

**ubus first, as proof.** The design PR lands the module + hook + tests with **ubus
unchanged**; a follow-up PR migrates ubus onto it (the promise's step 3):

| ubus file | Change |
|---|---|
| `engine.py` | shrinks to glue: zones with controllers, hand-off, `transfer_client_device`, registry seeding, the eviction predicate; delegates adjudication to `PresenceCore` |
| `coordinator.py` | `ClientPresence` → builds `ZonePresence` for `core.publish`; witness/completeness stays; expiry arming consults `earliest_attestation_deadline` |
| `device_tracker.py` | `UbusScannerEntity` subclasses `PresenceScannerEntity`; the `@final` redeclaration and manual subscribe go away |
| `const.py` | delete the duplicated option constants; `MIN_CONSIDER_HOME` stays |
| `config_flow.py` | `OPTIONS_SCHEMA = consider_home_options_schema(floor_seconds=MIN_CONSIDER_HOME)` |
| `__init__.py` | engine bootstrap shape unchanged (`hass.data[DOMAIN]` holds the ubus glue, which holds the `PresenceCore`) |

**The second consumer is a recipe, not a rewrite.** Any scanner integration gets
`consider_home` by: creating a `PresenceCore` in `hass.data[<domain>]`; registering a zone
per entry; publishing sightings + completeness from its coordinator; using
`PresenceScannerEntity`; exposing `consider_home` through `consider_home_options_schema`;
arming its timer from `earliest_attestation_deadline`. **The degenerate case reproduces
legacy `consider_home`** — a single `zone.home` scope whose source is complete whenever its
scans succeed reduces to "home until the window elapses, then `not_home`" — so the
grace-period behaviour falls out as a special case, not a parallel implementation.

**Nothing is ripped out first.** The legacy YAML path (`legacy.py`) keeps working untouched;
unifying it onto the core is a possible follow-up, not a precondition (§10).

---

## 9. Test plan

Port ubus `DESIGN.md` §10's rule cases to integration-agnostic unit tests driving synthetic
sightings — no ubus types in the module's suite:

- **Every case of §8's rule:** a fresh sighting holding its zone through the seer's death;
  a scoped veto stamping `not_home`; attestation stickiness holding `not_home` for the
  attestation's zone's window then decaying to `unavailable`, measured under two entries
  with different windows; a superseded-but-fresh stamp delaying no `not_home`; a zone that
  never saw the device failing to veto while one that saw it does; the never-seen and
  post-restart fallbacks; a larger window never re-claiming a superseded sighting; the
  polling-disabled (inert-window) variant.
- **Zone lifecycle:** withdraw keeps the veto pending, forget retires it, a rebind retires
  the old zone, a restart clears `Seen(D)`.
- **Delivery:** `subscribe` bootstraps; changed verdicts are scoped; the eviction predicate
  drops unreferenced records.
- **Definition surface:** the schema rejects below the floor; `consider_home_window` floors;
  the seconds form round-trips.
- **Hook:** bootstrap, state/`in_zones`/`source`/`available`, option inertness.
- **Degenerate single-zone case** reproduces legacy `consider_home`.
- **Scheduler** (if extracted): the cap, FIFO arrival order, no dupes, settle-drains-FIFO,
  the stale marker, and whichever cancellation semantics §7 decides.

---

## 10. Open questions

Recorded so the design PR does not paper over them. None blocks the design; each is a
decision for the maintainer agreement.

1. **Scheduler cancellation semantics** (§7) — cancel deferred submissions on removal vs
   the queue's bounded-waste default; whichever is chosen becomes Core API.
2. **The base hook's shape** (§6.4) — method name and where `BaseScannerEntity` consults
   it. The `@final` reservation exists to keep external subclasses from tampering; the hook
   must stay within that intent.
3. **Naming** — `PresenceCore` vs alternatives; `presence.py` vs `adjudication.py`;
   `label` vs `hostname`; the scheduler's name and placement.
4. **Changed-device delivery** — a callback (recommended; ubus fires its own signal from
   it) vs an event on a caller-provided event type.
5. **Legacy YAML unification** — routing `legacy.py`'s `consider_home` onto the core. A
   follow-up, not this PR.
6. **Per-device window overrides** and **cross-integration merging** — both deferred; the
   design keeps them possible (opaque `tracked_device_id`s, a caller-supplied window default).
7. **i18n** — option labels stay per-integration in `strings.json`.