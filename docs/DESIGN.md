# Starah — design

*Starah* (Sanskrit: “levels”) lets the human who owns a Linux machine delegate
privileges that are normally gated by root to AI agents, in five levels, and keeps the
human in charge of everything above the chosen level.

## Does this need a modified kernel?

No. Linux already splits “root” into parts that a userspace broker can hand out:

| Need | Existing mechanism |
|---|---|
| Tell an agent from the human, unforgeably | A separate UID per agent. The kernel stamps it on every process and on every socket peer (`SO_PEERCRED`), which is how D-Bus and polkit learn who is asking. |
| Decide privileged operations | polkit. systemd, logind, NetworkManager, udisks, accountsservice, TulsiOS's tulsid and most desktop daemons ask polkit before doing anything privileged, and polkit's rules can hand the decision to a program (`polkit.spawn`). |
| Keep an agent from going around the decision | systemd's sandbox: `NoNewPrivileges` (setuid `sudo`/`su`/`pkexec` cannot raise privileges), an empty capability bounding set, read-only system, no home directories, seccomp-based protections. |
| Finer rules later | Landlock and BPF-LSM (both in mainline, unprivileged or loadable), not needed for this version. |

A kernel change would only be needed for new kernel object types or for intercepting
operations that never pass through a daemon. Starah's design keeps every privileged
operation behind a daemon that asks polkit, so it doesn't need one.

## Model

- **Agents** are declared by the system configuration. Agent `x` is the system user
  `starah-x` in group `starah-agents`, with a workspace `/var/lib/starah-agents/x`.
- **Levels**:

  | Level | Name | On its own | Asks the human | Never |
  |---|---|---|---|---|
  | 0 | Observe | read-only actions | — | everything else |
  | 1 | Propose | read-only actions | routine, admin, sensitive | forbidden |
  | 2 | Routine | + routine | admin, sensitive | forbidden |
  | 3 | Administer | + admin | sensitive | forbidden |
  | 4 | Delegate | + sensitive | — | forbidden |

- **Classes**: every polkit action id is in one class (`data/classes.json`). Exact ids
  win over prefixes, the longest prefix wins, and unknown actions are *sensitive*.
  - **observe**: reads state only.
  - **routine**: low-risk and easily undone, such as browser extensions or mounting a disk.
    On TulsiOS this includes installing software and turning features on or off
    (`org.tulsi.apply`): such a change lives in a NixOS generation, so `tulsi undo` or
    booting the previous generation undoes it completely. The human is asked about what a
    rollback cannot undo, not about what sounds risky.
  - **admin**: system administration: free-form configuration edits that reach outside a
    generation (`org.tulsi.configure`: accounts, boot, file systems, activation scripts,
    service code), services, network, power.
  - **sensitive**: can take over the machine or its data: unit files, raw disks,
    containers and VMs.
  - **forbidden**: never delegated, at any level: Starah itself (`org.starah.*`),
    accounts and passwords, `pkexec`.
- **Requests and grants**: when the level says “ask”, the attempt is refused and a
  request is filed. When the human approves:
  - a refused polkit action (**polkit** kind) is granted for N minutes, limited to the
    same detail (for systemd, the same unit); the agent's retry then succeeds;
  - a change the agent described beforehand (**ask** kind, used by tulsi-mcp) is granted
    for exactly one use.

  Requests expire after 15 minutes. Changing levels drops all grants.

## Rules: the person's own refinements

The level table is the same for everyone. A person who wants more, such as "Codex may
install packages on its own, but nothing else" or "no administration at night",
writes it as a script: `/var/lib/starah/rules.rhai` (root, 0600; `/etc/starah/rules.rhai`
points to it), in [Rhai](https://rhai.rs), a small scripting language made for
embedding.

```rhai
fn decide(req) {
    if req.agent == "codex" && req.action == "org.tulsi.apply"
        && req.changes.len() > 0
        && req.changes.all(|c| c.starts_with("+ package")) {
        return "allow";
    }
    if req.class == "admin" && (req.hour >= 22 || req.hour < 7) {
        return "deny";
    }
    "default"
}
```

- **What it decides:** every check and ask about an agent calls `decide(req)`.
  - It answers `"allow"`, `"ask"` (a request, as usual), `"deny"`, or `"default"`,
    which hands the decision to the level table.
  - `req` has `agent`, `level` and `level_name`, `action`, `class`, `detail` (the
    systemd unit or tulsi's summary), `title`, `reason` and `changes` (what a
    cooperating agent described), `hour` and `weekday` (local time), and `table`
    (the level table's verdict).
- **What it can't change:**
  - The forbidden class is denied whatever the script says.
  - A script that fails or runs too long (100,000 operations) counts as the stricter of
    the table's verdict and "ask", and the failure is audited.
  - The engine has no files, network, processes, modules or `eval`.
- **Editing:**
  - **`starah rules edit`** (also Agent Privileges › Edit Rules…) works like visudo.
    The person edits a private copy in `$VISUAL`/`$EDITOR`, then starahd compiles it
    and tries it on each agent (`CheckRules`).
    - A script that doesn't compile or fails is never installed: it reopens, or is
      dropped.
    - Installing (`SetRules`) asks for the administrator password, keeps the version
      before for `starah rules undo`, drops existing grants, and is audited.
  - **Root can also edit the file directly** (`sudoedit /etc/starah/rules.rhai`).
    starahd notices the change before the next decision. A file that doesn't compile is
    refused: the last good rules stay, and `starah rules show` and the window say so.
- **Who can see them:** agents can neither read nor change the rules. Every check and
  ask in the audit log carries the hash of the rules that decided it. Try a decision
  with `starah rules test AGENT ACTION [--change C]…`.

## Learned rules (optional): answers that last

Like the early personal firewalls, Starah can grow rules from the person's answers:
start from a level, get asked about anything new, and answer "always" when the answer
won't change. It is **off until the person turns it on** (Agent Privileges' "Remember
my answers", or `starah learned on`), since not everyone wants it.

- **Answers:** with learning on, the Agent Request window offers **Deny Always** and
  **Allow Always** next to Reject (still the default) and Allow Once
  (`starah approve|reject ID --always SCOPE`). "Always" reaches, as the person picks it:
  - **detail:** this permission on exactly this unit, package or other detail;
  - **action:** this permission, whatever its detail (the only choice for a change a
    cooperating agent described, which has no detail);
  - **class:** every permission of this kind (not offered for *sensitive* ones, which are
    only remembered one permission at a time).
- **Deciding:** forbidden first (never learned), then the learned rules, then the Rhai
  script, then the level table. Among learned rules the most specific wins, and at the
  same scope a deny wins. An allow also grants the request at once, as Allow Once does.
- **Data, not code:** `policy.json` keeps each rule with who answered, when, the request
  it came from, and how often and when it was last used. Levels changing don't touch
  them. **Agent Privileges › Learned Rules…** (`starah learned`) lists them; each can be
  forgotten, or all of an agent's, and it is asked again.
- **Off again:** the rules are kept but not used, and every answer is for that time
  only. Turning learning on or off asks for the administrator password, drops current
  grants, and is audited.
- **Audit:** a decision made by a learned rule carries its id (`"learned"`); learning,
  forgetting and each "always" answer are logged. Agents can neither list nor change
  learned rules.

## Planned: agents talking to agents, and agents from other machines

From feedback (2026-12-07): people want agents from a NAS or another computer let into a
machine visibly and deliberately, not by opening a whole network to them (a VPN such as
Tailscale), and agents talking to each other locally (A2A), all under one permission
structure built up interactively. The learned rules above are its first part.

- **A local A2A broker:** starahd hosts an A2A registry (A2A 1.0, Linux Foundation):
  agent cards from the agents declared in Starah. Calling another agent's skill is the
  action `org.starah.a2a.send` with detail `TO/skill`, asked or learned like any other.
  Each agent's endpoint is a socket only Starah reaches, so agents can't talk directly.
- **Starah Gate:** `starah-gate`, off by default, listens on one port on interfaces the
  person picks, with mutual TLS and pinned keys: being on the network grants nothing.
  - Machines **pair** like Bluetooth: a short code and fingerprint, confirmed with the
    administrator password, audited, unpairable at any time.
  - A paired machine's agent becomes a Starah principal (`nas.paperless`) with its own
    level (Observe by default), learned rules and audit, exactly like a local agent. It
    never gets a shell or a network route.
  - It reaches only what the machine exposes, each asked the first time: the MCP tools
    (tulsi-mcp on TulsiOS), A2A tasks to local agents, folders shared by name (read-only
    or read-write), and commands run as its own sandboxed agent (as `starah run`), with
    their output sent back.
  - `starah-peer`, an OCI image, runs next to the agents on a NAS (Docker, Podman,
    Synology, Unraid, TrueNAS) and presents them to paired gates.
  - A **Connections** page: paired machines, their agents, what they are doing now,
    pause, unpair, and "ask about everything again".
- **Local and point-to-point, never an online service.** A2A is a protocol (agent cards,
  tasks and messages over HTTP(S) and JSON-RPC, directly between agents), not a hosted
  message system, and Starah uses no relay of anyone's: its A2A traffic never leaves the
  person's own machines.
  - On one machine, Starah is the hub: agents reach each other only through starahd,
    over local sockets, with no network at all.
  - Between machines, it goes Gate to Gate, directly between paired machines (a LAN, or
    a VPN used only as the road). There is no cloud, account or third party.
  - The whole path is agent → Starah → Gate ⇄ Gate → Starah → agent, and each machine's
    Starah decides for its own side.
  - An agent's own model API (online or local) is separate: that is the agent's traffic,
    not Starah's.
- Then Landlock and network rules per agent (below).

## Components

```
 human session                    system                          agent (sandboxed)
 ─────────────                    ──────                          ─────────────────
 starah-session ──SetPolicy──▶  starahd (root)  ◀──Ask──────────  tulsi-mcp / any program
  (setup, summary,  ◀─RequestAdded─  │  ▲                           │
   Agent Request)  ──Decide──▶       │  └─Check── starah-polkit-check ◀─ polkit rule
                                     │                                     ▲
 starah run ──Run(fds)──▶ systemd transient unit (User=starah-x,          │
                          NoNewPrivileges, ProtectSystem=strict, …) ──────┘
                                                    privileged call ─▶ daemon ─▶ polkit
```

- **starahd** (`org.starah.Broker1`, system bus, root):
  - holds the levels (`/var/lib/starah/policy.json`), pending requests and grants;
  - writes every decision to `/var/lib/starah/audit.jsonl` and to the journal;
  - identifies callers by the uid the bus reports: root, polkitd's user, an agent, or a
    human. Agents can never call SetPolicy, Decide, Run, Requests or AuditLog.
  - Humans need the polkit actions `org.starah.configure` (always the admin password),
    `org.starah.decide` and `org.starah.run`. The NixOS option `adminsWithoutPassword`
    lets active local wheel members use the last two without a prompt.
- **The polkit rule** (`/etc/polkit-1/rules.d/00-starah.rules`):
  - It runs before all other rules. For any subject in `starah-agents` it spawns
    `starah-polkit-check ACTION USER DETAIL`, which asks starahd's `Check`.
  - The answer is final (YES or NO), so no later rule can give an agent more.
  - Any failure (starahd down, timeout) answers NO.
- **starah run**:
  - starts a program as an agent: starahd creates a transient systemd service with the
    caller's stdin/stdout/stderr (file descriptors passed over D-Bus);
  - `starah run` waits for the program and exits with its status;
  - this is how the Ocimum Assistant runs tulsi-mcp.
- **starah-session** (OTK), a user service in every graphical session:
  - **Starah Setup** while the levels were never confirmed;
  - **Agent Privileges** at later logins (it can be turned off) and from the menu;
  - an **Agent Request** window for every request, with the agent, permission, reason,
    changes and diff. Reject is the default.

## Threat model

**Protected:**
- An agent process cannot gain privileges beyond its level by:
  - running `sudo`, `su`, `pkexec` or other setuid programs (`NoNewPrivileges`,
    `RestrictSUIDSGID`);
  - using capabilities (empty bounding set);
  - writing system files (`ProtectSystem=strict`; its workspace is the only writable
    place);
  - reading home directories (`ProtectHome`);
  - pretending to be the human: the kernel's uid on the socket decides, and agents
    cannot call Starah's human-only methods;
  - talking polkit into it through other rules: Starah's rule is first and final for
    agent accounts.
- Every authorization question about an agent, every request, every decision and every
  agent start is in the audit log.

**Not protected, by design or for later:**
- **Privileged operations that do not go through polkit.** An example is a daemon that
  trusts any local caller. Starah cannot see those; the sandbox limits what the agent can
  reach. Landlock/BPF-LSM rules per agent are the next step.
- **Network access.** Agents can use the network (they need their model API). Network
  policy per agent is not in this version.
- **Data the human gives the agent.** Anything placed in the agent's workspace or passed
  on its stdin is the agent's.
- **Agents started outside Starah.** A program the human runs as themselves has the
  human's privileges. Starah covers agents started with `starah run` (or as configured
  services). Distributions can wrap agent CLIs so they always start through it
  (TulsiOS does, ADR 0028 there).

## Interactive sessions

`starah run --interactive --agent NAME -- CMD…` runs a terminal agent (a coding-agent
CLI) as its own user, on the human's terminal, in their project folder.

- **Terminal:** the client opens a pseudo-terminal and passes its name. starahd checks
  it belongs to the caller, and systemd opens it as the unit's controlling terminal.
  The client relays keys, output and the window size. If it goes away, the unit is
  stopped.
- **Files:** a root unit (`starahd --prepare-session`) checks that the current folder
  is the caller's, inside their home and not the home itself. It mounts the folder at
  `/run/starah/sessions/UNIT` with an idmapped bind mount (the caller's uid and gid
  appear as the agent's), and the unit binds it back at the same path. The rest of
  `/home` is an empty tmpfs. What the agent writes is stored as the caller's.
  `--end-session` unmounts it.
- **Home:** `/var/lib/starah-agents/NAME/home/PERSON` (0700, the agent's), with the
  links in `agents.NAME.homeLinks`. Only `TERM`, `COLORTERM`, `LANG`, `LC_*`, `TZ`,
  `NO_COLOR` and `*_API_KEY` / `*_BASE_URL` / `*_API_BASE` pass from the terminal.
- **The whole home:** a person may let an agent use their whole home
  (`SetHomeAccess`, `starah home AGENT on|off`, a switch in Agent Privileges; asks
  for the administrator password, audited). The agent then gets their home, with
  `HOME` set to it: their logins, settings and SSH keys.
- **Drives:** a person may let an agent start in a folder on their USB sticks and
  external drives, `/run/media/PERSON/DRIVE[/…]`.
  - It is set with `SetDriveAccess`, `starah drives AGENT on|off`, or a switch in Agent
    Privileges; it asks for the administrator password and is audited.
  - It is separate from whole-home access. The agent gets only that folder, with its own
    home, and `TemporaryFileSystem=/run/media` hides the person's other drives.
  - A drive whose format can't be idmapped is refused, with its format named.
- **Read-only home folders** (`services.starah.readOnlyHomePaths`, e.g. `Express`):
  folders of the person's home that every interactive session sees read-only, at
  their own path (`BindReadOnlyPaths`).
  - They are for tools the person installed for themselves: the agent can run them but
    not change them, so an agent can't replace its own binary there.
  - A folder that doesn't exist, or that is a link out of the home, is skipped.
- **A learned "Allow Always" is a standing approval.** It is the person's choice, shown
  and forgettable, but while it stands the agent isn't asked. It can't reach the
  forbidden class, and can't cover the whole sensitive class.
- **A human who approves everything.** Requests show what will happen. Rejecting is the
  default, but the decision is the human's.

## Prototype status (2026-11-14)
- **Done:**
  - the policy engine (`starah-policy`, unit-tested level × class table, grants and
    request lifecycle);
  - starahd, `starah`, `starah-polkit-check`;
  - the NixOS module;
  - starah-session (OTK);
  - the VM test `checks.agents`, which uses real systemd and polkit.
- **TulsiOS:**
  - the Ocimum Assistant's tulsi-mcp runs as agent `assistant` (`--approval starah`);
  - the Ocimum Desktop enables Starah;
  - the setup window appears at first login.
- **Next:**
  - Landlock file rules per agent and network policy;
  - agents as long-running services (`starah-agent@`);
  - a panel indicator for pending requests;
  - more action classes (CUPS, Flatpak, firmware updates);
  - several administrators.
