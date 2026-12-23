// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// benchhand.toml, the configuration file (spec 009, FR-061 to FR-063). Each table is another spec's settings
// model, and each lands as an additive minor version once that model has merged (plan, Contracts 1).

import "@typespec/json-schema";
import "../envelope/envelope.tsp";
import "../jobs/job.tsp";
import "../kernel/settings.tsp";
import "../project/drawing.tsp";
import "../provider/settings.tsp";
import "../tool/audit.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/config/benchhand/")
namespace Config.Benchhand;

/** Provisional: one benchhand.toml, the user's or the project's, and their merge. Every table is optional, and a missing table or file gives each owner's defaults. The object is closed, so an unknown table or key is refused */
@summary("BenchhandConfig")
@id("https://benchhand.dev/contracts/config/benchhand.schema.json")
@extension("x-version", "0.24.0")
@extension("x-status", "provisional")
model BenchhandConfig {
  /** The providers table, spec 010's provider settings: the manifests a file adds and the deadline overrides. A project's file may select among the providers the user's file authorized and lower their deadlines, but a manifest location it alone names stays unstarted until the user's file names it (spec 009, FR-061) */
  providers?: Provider.Settings.ProviderSettings;

  /** The flow table, the flow engine's bounds (spec 001, FR-063, FR-064, FR-067 and FR-070; research R19). The file-size and YAML-depth bounds of a flow file are fixed (ADR-0026) */
  flow?: FlowSettings;

  /** The jobs table, spec 004's job settings (spec 004, research R21) */
  jobs?: Jobs.Job.JobSettings;

  /** The assembly table, the bounds of the assembly rules (spec 006, FR-055; research R21) */
  assembly?: AssemblySettings;

  /** The record table, the length of a quote a finding shows (spec 007, FR-040; research R16) and the largest record YAML file the host parses (owner decision 2026-12-14; bead bhn-kbhak). The other read bounds of a record file are fixed (ADR-0026) */
  record?: RecordSettings;

  /** The evidence table, the job threshold of evidence.assess: over either bound the assessment runs as a job and the call answers pending (spec 007, FR-044; research R16) */
  evidence?: EvidenceSettings;

  /** The chain table, the bounds on a call's arguments (spec 011, FR-069; research R21) */
  chain?: ChainSettings;

  /** The audit table, spec 011's audit settings (spec 011, FR-047 and FR-071; research R21) */
  audit?: Tool.Audit.AuditSettings;

  /** The envelope table, the result bound and the limits of the saved results behind a retrieve handle (spec 008, FR-037 and FR-048; research R19) */
  envelope?: Envelope.Envelope.EnvelopeSettings;

  /** The server table, the MCP server's request, concurrency, shutdown and root-discovery bounds (spec 014, FR-006, FR-026, FR-038 to FR-040) */
  server?: ServerSettings;

  /** The freecad table, the waits of the FreeCAD runtime: the version read, the probe and an addon's fetch (spec 015, FR-040; research R12). The addon fetch's byte cap is fixed (ADR-0026) */
  freecad?: FreecadSettings;

  /** The kernel table, the build kernel's worker count and diff time budget (spec 016, FR-018, FR-040 and FR-051; research R11; spec 009, FR-062). The caps of FR-066 to FR-070 are fixed (ADR-0026) */
  kernel?: Kernel.Settings.KernelSettings;

  /** The project table of a project's benchhand.toml: its id and units, and the product identity the report shows (design-v8.3 §§1, 2) */
  project?: ProjectSettings;

  /** The machines table: the machine id each process uses, one per process, such as fdm = "h2d" (design-v8.3 §7) */
  @extension("propertyNames", #{ pattern: "^[a-z][a-z0-9_]*$" })
  machines?: Record<MachineId>;

  /** The source table: what a version captures beyond the authored files, and what the handover zip leaves out (design-v8.3 §§1, 10) */
  source?: SourceSettings;

  /** The build table: the default kernel, and the input files a model opens while it builds (design-v8.3 §§1, 2) */
  build?: BuildSettings;

  /** The git table: whether a named save moves the branch, and the prefix of version tags (design-v8.3 §§1, 4, 12) */
  git?: GitSettings;

  /** The drawing table: the product's part-sheet defaults, its projection, standards, default sheet sizes and tolerance policies (design-v8.7 §10 Part sheets) */
  drawing?: Project.Drawing.ProjectProductDrawing;
}

/** A machine id of the machine library or the project's machines.toml */
@pattern("^[a-z0-9][a-z0-9_-]*$")
scalar MachineId extends string;

/** A file path relative to the project folder, with / separators: not absolute, no . or .. segment, and none of the characters a portable name refuses (<>:"|?*\\, NUL and control characters), so it can't name a URL or leave the project (design-v8.3 §1) */
@pattern("^[^/\\\\:<>\"|?*\\u0000-\\u001f][^\\\\:<>\"|?*\\u0000-\\u001f]*$")
@extension("not", #{ pattern: "(^|/)\\.{1,2}(/|$)" })
scalar ProjectRelativePath extends string;

/** A glob relative to the project folder, such as jigs/**: the rules of ProjectRelativePath, with * and ? allowed */
@pattern("^[^/\\\\:<>\"|\\u0000-\\u001f][^\\\\:<>\"|\\u0000-\\u001f]*$")
@extension("not", #{ pattern: "(^|/)\\.{1,2}(/|$)" })
scalar ProjectGlob extends string;

/** The project table of benchhand.toml. project.open(init=true) writes id; a blank identity field counts as unknown, and the reader never gives a placeholder (design-v8.3 §§1, 2) */
model ProjectSettings {
  /** The project id, a ULID; it names the private refs and the lock, so renaming the folder keeps its history */
  @pattern("^[0-9A-HJKMNP-TV-Z]{26}$")
  id?: string;

  /** The length unit of parameters and placements; v1 takes mm only */
  units?: ProjectUnits = "mm";

  /** The product's title */
  title?: string;

  /** Who makes the product */
  maker?: string;

  /** How to reach the maker */
  contact?: string;

  /** Who licenses the design */
  licensor?: string;
}

/** The source table of benchhand.toml (design-v8.3 §§1, 10) */
model SourceSettings {
  /** Globs of more files a version captures, beyond the authored files, lib/** and assets/** */
  @uniqueItems
  extra?: ProjectGlob[];

  /** Globs of source that is committed but left out of the handover zip */
  @uniqueItems
  no_redistribute?: ProjectGlob[];
}

/** The build table of benchhand.toml (design-v8.3 §§1, 2) */
model BuildSettings {
  /** The kernel a part builds on when its part.toml names none */
  @pattern("^[a-z][a-z0-9_-]*$")
  kernel?: string;

  /** The files a model opens while it builds, by input name. Each is source; a part binds a model parameter to one in its [inputs] table, and the build hands the kernel a staged copy */
  @extension("propertyNames", #{ pattern: "^[A-Za-z_][A-Za-z0-9_-]*$" })
  inputs?: Record<ProjectRelativePath>;
}

/** The git table of benchhand.toml (design-v8.3 §§1, 4, 12) */
model GitSettings {
  /** Whether a named save moves the checked-out branch: ask once, always, or never (tag only). A repo benchhand creates gets always */
  branch?: GitBranchMode;

  /** The prefix of version tags, <prefix><semver>; it holds no /, and is fixed after the first version */
  @pattern("^[A-Za-z0-9._-]+$")
  tag_prefix?: string = "v";
}

/** The flow table of benchhand.toml. Each field is a limit in spec 009's limit registry, which holds its ceiling; each layer overrides the ones below it within that range (ADR-0026; spec 001, research R19) */
model FlowSettings {
  /** The most issues one load reports before it counts the rest (spec 001, FR-063) */
  @minValue(1)
  max_issues?: integer = 100;

  /** The most characters of a finding's excerpt (spec 001, FR-064) */
  @minValue(1)
  excerpt_max_chars?: integer = 200;

  /** How many attempts in a row a finding has before it goes to chat for the owner (spec 001, FR-070) */
  @minValue(1)
  escalate_after_attempts?: integer = 3;

  /** The most packets the issue view holds (spec 001, FR-067) */
  @minValue(1)
  max_view_packets?: integer = 200;

  /** The project's current stage in its flow.toml, which flow.advance and flow.loop_back write; omitted, the first stage. It is not a limit (design-v8.3 §5 Flow graph) */
  @pattern("^[a-z][a-z0-9_]*$")
  stage?: string;
}

/** The assembly table of benchhand.toml. Each field is a limit in spec 009's limit registry, which holds its ceiling; each layer overrides the ones below it within that range (ADR-0026; spec 006, research R21) */
model AssemblySettings {
  /** How many levels of subassemblies one assembly may nest (spec 006, FR-055) */
  @minValue(1)
  max_depth?: integer = 32;
}

/** The record table of benchhand.toml. Each field is a limit in spec 009's limit registry, which holds its ceiling; each layer overrides the ones below it within that range (ADR-0026; spec 007, research R16) */
model RecordSettings {
  /** The most characters of a quote a finding shows (spec 007, FR-040) */
  @minValue(1)
  quote_max_chars?: integer = 120;

  /** The most bytes of one record YAML file the host parses. A larger file is refused with record.too_large before it is read whole. The floor is 1 KiB, and the ceiling is the fixed 4 MiB text-read cap (ADR-0026; owner decision 2026-12-14) */
  @minValue(1024)
  yaml_max_bytes?: integer = 1048576;
}

/** The evidence table of benchhand.toml. Each field is a limit in spec 009's limit registry, which holds its ceiling; each layer overrides the ones below it within that range (ADR-0026; spec 007, research R16) */
model EvidenceSettings {
  /** The most packets a version manifest may list as carried before evidence.assess runs as a job (spec 007, FR-044) */
  @minValue(1)
  job_threshold_packets?: integer = 200;

  /** The most bytes of the files a version manifest and its carried check bundles' manifests list before evidence.assess runs as a job (spec 007, FR-044) */
  @minValue(1)
  job_threshold_bytes?: integer = 268435456;
}

/** The chain table of benchhand.toml. Each field is a limit in spec 009's limit registry, which holds its ceiling; each layer overrides the ones below it within that range (ADR-0026; spec 011, research R21) */
model ChainSettings {
  /** The largest arguments of one call, in bytes (spec 011, FR-069) */
  @minValue(1)
  max_arguments_bytes?: integer = 1048576;

  /** How many levels the arguments of one call may nest (spec 011, FR-069) */
  @minValue(1)
  max_arguments_depth?: integer = 64;
}

/** The server table of benchhand.toml. Each field is a limit in spec 009's limit registry, which holds its ceiling; each layer overrides the ones below it within that range (ADR-0026; spec 014, FR-040) */
model ServerSettings {
  /** The largest request the server reads, in bytes. At start it must be at least the argument bound the chain enforces plus 64 KiB (spec 014, FR-038) */
  @minValue(1048576)
  max_request_bytes?: integer = 2097152;

  /** The most calls that run at once (spec 014, FR-039) */
  @minValue(1)
  max_in_flight_calls?: integer = 8;

  /** The most calls that wait for a free slot; a call past it is refused (spec 014, FR-039) */
  @minValue(0)
  max_waiting_calls?: integer = 64;

  /** How many seconds the server lets running calls finish after the first end signal (spec 014, FR-006) */
  @minValue(1)
  shutdown_grace_s?: integer = 10;

  /** How many seconds the server waits for the client's roots before it binds the working directory (spec 014, FR-026) */
  @minValue(1)
  roots_discovery_timeout_s?: integer = 2;
}

/** The freecad table of benchhand.toml. Each field is a limit in spec 009's limit registry, which holds its ceiling; each layer overrides the ones below it within that range (ADR-0026; spec 015, FR-040; research R12) */
model FreecadSettings {
  /** How long reading a FreeCAD candidate's version may take, in seconds (spec 015, FR-007) */
  @minValue(1)
  version_read_timeout_s?: integer = 15;

  /** How long the FreeCAD probe may take, in seconds (spec 015, FR-036 to FR-038) */
  @minValue(1)
  probe_timeout_s?: integer = 120;

  /** How long fetching one addon's commit archive may take, in seconds (spec 015, FR-021) */
  @minValue(1)
  addon_fetch_timeout_s?: integer = 600;
}

/** The length unit of a project's parameters and placements; v1 takes mm only */
union ProjectUnits {
  "mm",
}

/** Whether a named save moves the checked-out branch: ask once, always, or never */
union GitBranchMode {
  "ask",
  "always",
  "never",
}

@@example(BenchhandConfig, #{});
@@example(
  BenchhandConfig,
  #{
    providers: #{
      manifests: #[
        "providers/kernel-local/benchhand-provider.toml",
        #{
          path: "/home/dev/providers/solver-casadi/benchhand-provider.toml",
          sha256: "0854c321d7b5270dde084b908806a78f8f201ee929cf9316f75bf9a30ec8922a",
        }
      ],
      timeouts: #{ `solver/solve`: 1800 },
    },
    flow: #{ max_issues: 50, excerpt_max_chars: 400 },
    record: #{ quote_max_chars: 200 },
    audit: #{ retention_days: 60 },
    server: #{ max_in_flight_calls: 4, shutdown_grace_s: 30 },
    freecad: #{ probe_timeout_s: 300 },
    kernel: #{ build_workers: 8, diff_time_budget_s: 60 },
  }
);
