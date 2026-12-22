# Security and authority model

Proposed controls; no security assessment of a running Kadasta exists yet.

Current Windows behavior: human Rooms and agent-owned pages intentionally share
one live Gecko profile and login by default. Agent page ownership restricts
command targets; it does not separate account identity or storage. Logging out
affects both. Use `--isolated-worker` for the optional separate profile. The
task-container and grant controls below remain proposed architecture.

## Trust boundaries

| Actor/component | Trust and authority |
|---|---|
| Human product chrome | Trusted local UI; creates/restricts grants and takes control |
| Firefox parent and fixed Kadasta modules | Privileged trusted computing base; owns browsing contexts and final dispatch guard |
| Rust broker | Trusted policy, queue, journal and agent gateway; no arbitrary model code |
| Gecko content processes | Untrusted page execution under upstream sandbox/site isolation |
| Page text, DOM, screenshot content, site messages | Untrusted data; cannot authorize commands or override policy |
| External agent | Scoped client; may be mistaken, compromised or influenced by pages |
| Local process with arbitrary same-user shell access | Outside the protection guaranteed by the API boundary |

Separate processes, containers, tokens and Rust memory safety do not contain an attacker already able to read the user's files or control same-user processes. Strong agent containment requires a constrained OS principal/VM with mediated resources and is not a v1 claim. A compromised privileged browser parent remains a product compromise.

## Required invariants

1. Only trusted host actions create grants, select existing identities, resume ownership or approve privileged browser prompts.
2. A command must pass both broker policy and host-local guard checks; local human revocation always wins for commands not yet dispatched.
3. Agent authority is tied to host boot, principal/connection, task/pages, frame origins, operations, grant revision and epoch. Neither content actor messages nor agent-supplied booleans establish trust.
4. No raw debugger, arbitrary host eval, cookie export, unrestricted host fetch or filesystem access in the ordinary agent API.
5. Sidecar link loss immediately disables automation locally. Human takeover stays available during queue stalls, disk failures and broker crashes.
6. Uncertain effects are quarantined from automatic replay. Closing a tab, aborting an operation or killing a process is not remote rollback.
7. A new task container does not inherit the default human identity; existing-identity access is explicit and visible.
8. Data shown in product chrome uses text rendering and safe artifact URLs. Website strings never become privileged HTML, scripts, commands or path fragments.

## Containers, profiles and cleanup

Container mode is a scoped storage separation feature inside one Gecko profile. Qualify cookies, localStorage, IndexedDB, caches and worker behavior individually; document shared profile services/metadata/permissions/extensions. Do not describe a container as a profile or OS sandbox. Extensions with broad authority and browser parent code remain trusted and can cross this logical separation.

Temporary containers can persist data on disk until cleanup and may leave historical artifacts. Cleanup targets must be recorded at creation, confined to task-owned contexts/artifacts and revalidated against the profile mapping before deletion. Never recursively delete an inferred profile path. Human/default containers and unrelated profiles are protected. Crash recovery reports incomplete cleanup rather than pretending data was memory-only.

Dedicated-profile mode uses an independently locked profile and host instance/window. It still shares the OS user unless separately constrained. A task using an account in another container/profile may still affect the same server-side account.

## Observation and content actors

Register fixed JSActors only for relevant page principals/frames and route through the parent-owned task registry. Validate actor sender, actual browsing context, current principal/origin and document generation. Untrusted content cannot select another page/frame's target, invoke arbitrary privileged methods or fabricate a grant. Native AX text must still be sanitized and budgeted.

Keep actor scope narrow and their extraction/read logic bounded. Content can race layout, spoof semantic names and trigger navigations. Resolve refs uniquely, validate current document and hit target, enforce operation deadlines, and invalidate on ambiguity. Never execute page-supplied code as product instrumentation.

## Network and sensitive actions

V1 advertises navigation and frame-origin admission only. Check agent-requested navigation, committed redirects and frame actions, but do not call that strict egress confinement. Browser subresources, workers, WebSockets, downloads, DNS/private-network access and caches require independent enforcement paths. A strict-egress capability remains unavailable until every advertised path passes adversarial fixtures.

An agent allowed to read sensitive pages and enter arbitrary text into a permitted site may transmit that data. There is no universal DLP guarantee. User login sharing conveys account authority even when raw cookies/passwords are hidden. Separate export/model-provider scopes and display what data may leave the local machine.

Downloads, uploads, clipboard, camera/microphone/location, popups and external protocols default to no agent capability. Host UI may offer a concrete decision later. Bind any future approval to destination, payload/artifact digest, operation, expiry and relevant document/policy revision; a generic “allow clicks” grant does not classify every purchase/delete/message safely.

No mandatory external model service, analytics or crash upload is part of v1 architecture. Later integrations need explicit configuration and retention behavior.

## Local transports

Host/core uses inherited anonymous pipes from a fixed bundled executable. Agent gateway uses Windows named pipes with explicit current-user DACL and local-client restrictions, or Linux Unix-domain sockets in a user-owned runtime directory with restrictive permissions and peer checks. Connection credentials are additional authentication, not a substitute for OS access control.

Do not expose the host channel at the agent endpoint. Do not put tokens in arguments, logs or ordinary UI state. Fail closed when runtime directory ownership, symlink safety, ACLs or peer checks cannot be established. Never claim POSIX mode flags enforce Windows ACLs.

Production does not enable Firefox's raw remote-debugging port or privileged system-access mode. Development BiDi sessions use synthetic profiles and remain outside normal user operation. When evaluating them, account for automation preferences that can alter update behavior.

## Operational boundary

Preserve upstream sandbox, site isolation, certificate checks and permission controls. Pin source/build metadata, keep the downstream patch surface bounded, integrate upstream security fixes and rerun boundary fixtures. A release with unresolved host/input/isolation gates is not suitable for arbitrary logged-in browsing.

Detailed OS choices and update rules: [platforms](platforms.md). Failure and acceptance fixtures: [roadmap](roadmap.md). Sources are in the [evidence record](../research/gecko-framework/evidence.md).
