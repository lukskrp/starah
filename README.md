# Starah

Root/User privilege level abstraction management layer for users and sysadmins,
controlling what an AI agent has access to. Starah ("Levels" in Sanskrit) intends to
solve the usability vs. security problem of AI agents in Linux distros.

*Starah* (Sanskrit: “levels”) gives AI agents **levels of privilege** on Linux. The
person who owns the machine chooses, at first login, what each agent may do on its own.
Anything beyond that level waits for the person's approval. No kernel changes are
needed: Starah is a broker built from polkit, systemd's sandbox and separate accounts per
agent.

| Level | Name | The agent may, on its own |
|---|---|---|
| 0 | Observe | look, never change |
| 1 | Propose | nothing; every change is a request you approve |
| 2 | Routine | changes a rollback fully undoes (installing software, toggling features, browser extensions, mounting disks) |
| 3 | Administer | edit configuration freely, manage services |
| 4 | Delegate | everything except Starah itself, accounts and passwords |

## Use (NixOS)

```nix
{
  inputs.starah.url = "github:lukskrp/Starah";
  # in your configuration:
  imports = [ starah.nixosModules.default ];
  services.starah = {
    enable = true;
    agents.assistant.description = "My coding agent";   # level 1 until you choose
  };
}
```

```sh
starah run --agent assistant -- my-agent --flag   # run an agent, sandboxed, as starah-assistant
starah status                                     # agents and levels
starah requests; starah approve 3                 # answer requests from a terminal
starah audit 50                                   # what agents asked and what was decided
starah rules edit                                 # your own rules (a Rhai script), checked before use
starah learned on                                 # optional: remember "always" answers
starah approve 3 --always detail                  # allow this unit always (or: action, class)
starah learned; starah learned forget 1           # what was learned; forget a rule
```

In a graphical session, `starah-session` handles all of this. It shows the setup at first
login, a summary at later logins, and a window for each request. Each agent's level is
set on a vertical slider (`starah_session/slider.py`).
- The scale runs from cool blue (Observe) to warm red (Delegate), and the knob takes the
  colour of where it is. Delegate has a small yellow warning sign beside it: it is the
  risky choice.
- The knob grows while it is dragged, then springs onto the nearest level as it is let
  go.
- The arrow keys work too.

**What agents did.** The audit log also records what came of a request:
- A system service that made a change for an agent (TulsiOS' tulsid) reports it with
  `Broker1.Record` (root only). The log's `change` entry names the change (a commit)
  and who allowed it: the person who approved the request, the agent's level, or your
  rules.
- With `services.starah.homeSnapshots` set to a snapper command (`[ "snapper" "-c" "home" ]`),
  each interactive session on a folder under /home gets a `pre` snapshot before the
  agent starts and a `post` one when it ends (`snapshots` entry). Comparing them shows
  what the agent changed in your files. TulsiOS' Agent Activity shows both, with Undo
  and Put Back; Agent Privileges' **Activity…** button opens it when it is installed.

**Open With Starah** (`starah-session --launch [FOLDER]`) picks an installed agent, shows
the level it runs at, and starts it in FOLDER in a terminal, with
`starah run --interactive`. File managers offer it on a folder's right-click menu: Nemo
actions and a KIO service menu are installed with starah-session. An agent is offered
there when it declares the program that starts it
(`services.starah.agents.<name>.command`).

Interactive agents start in a project folder inside your home. Two settings in Agent
Privileges widen this for each agent, each asking for the administrator password:
- **your whole home** (`starah home AGENT on|off`);
- **USB sticks and external drives** (`starah drives AGENT on|off`). These are folders in
  `/run/media/YOU/`, and the agent sees only the one it starts in. The folder is shared
  through an idmapped mount, which FAT, ext4, btrfs and xfs support. exFAT and NTFS
  drives may not be shareable, and the agent then refuses to start, naming the format.

## Layout
- `crates/starah-policy`: the policy engine (levels, classes, requests, grants).
- `crates/starahd`: the broker (`org.starah.Broker1`).
- `crates/starah`: the CLI and `starah-polkit-check`.
- `apps/starah-session`: the OTK window.
- `data/`: D-Bus policy, polkit actions, action classes.
- `nix/`: packages, the NixOS module and the VM test.

See [docs/DESIGN.md](docs/DESIGN.md) for the architecture and the threat model. Starah
was made for [TulsiOS](https://github.com/lukskrp/TulsiOS) and works on any NixOS
system that has OTK from tulsipkgs.
