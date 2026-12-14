# Changelog

All notable changes to **Agent Monitor** are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [3.3.2] - 2026-12-13

### Fixed
- **Subagent, `/swarm` worker, and side-question titles in Antigravity**:
  - Orchestrator subagents and swarm workers previously fell back to `Conversation · <id>` because child sessions have no standalone annotation file or `USER_INPUT` line.
  - `Scripts/hook-handler.py` and `Sources/StateStore.swift` now trace child sessions (`brain/<parentId>/.system_generated/subagents/<childId>.json`, up to nested depth, plus `side_question_titles` in parent `.pbtxt`) to display the parent conversation name as the primary title and show the subagent's role (e.g. `↳ Course Info Browser`, `↳ Swarm Worker (...)`) cleanly on the subtitle line and in waiting notifications.

## [3.3.1] - 2026-12-11

### Fixed
- **Real sidebar conversation names instead of prompt snippets**:
  - Updated `Scripts/hook-handler.py` and `Sources/StateStore.swift` to resolve each conversation's actual name from Antigravity's local `annotations/<id>.pbtxt` (`title`), Claude Code's trailing `custom-title` / `agent-name` / `summary` entries, and GitHub Copilot's `session-state/<id>/workspace.yaml` (`name`, ignoring placeholder `"New session"`), immediately upgrading any prompt-based fallback both in hooks and on popover open / `state.json` reload.

## [3.3.0] - 2026-12-11

### Changed
- **Conversation titles on agent session rows & notifications**:
  - Agent session cards and waiting notifications now display each session's **conversation title** (fetched from Antigravity's official `ConversationService/GetConversation` API when available, or extracted cleanly from the conversation transcript / opening prompt across Antigravity, Codex, Claude Code, and GitHub Copilot) instead of showing `"No workspace"` when no folder is open.
  - When a session also belongs to a workspace folder, the workspace folder and model name appear neatly on a compact subtitle line below the conversation title.
  - Sessions without either a title or workspace fall back cleanly to `"Conversation · <shortId>"` / `"Conversación · <shortId>"`.

## [3.2.0] - 2026-11-26

### Added
- **GitHub Copilot support**:
  - Official monochrome GitHub Copilot vector logo (`assets/logos/copilot.svg`, rendered at 2x Retina in the Menu Bar and SwiftUI views).
  - Live quota polling via official Copilot CLI JSON-RPC (`copilot --headless --stdio --no-auto-update`, `account.getQuota`), showing `Premium requests` (with exact `used/entitlement` count) and Free-tier `Chat` / `Code completions` limits when applicable.
  - Real-time session tracking & traffic-light status via isolated user-level Copilot hooks (`~/.copilot/hooks/agent-monitor.json`, respecting `$COPILOT_HOME`).
  - Full 7-language localization across onboarding, dashboard, settings, notifications, and quota labels.

## [3.1.0] - 2026-11-24

### Added
- **Toggleable Antigravity 3P Models**: Added a switch inside the Antigravity card in **Settings** (`Show 3P Models (Claude / GPT)` in all 7 languages) persisted via `showAntigravity3PModels` in `~/.gemini/agent-monitor/preferences.json`. Disabling it hides the 3P Models section on the Dashboard, shrinks the popover height cleanly, ignores 3P buckets for Menu Bar percentages, and suppresses low-quota notifications for 3P models.

## [3.0.0] - 2026-11-24

### Added
- **Universal macOS binary (`arm64` + `x86_64`)**: CI and Release workflows now compile and `lipo` both Apple Silicon and Intel slices for macOS 14.0+, shipping `AgentMonitor-macOS.dmg` and `AgentMonitor-macOS.zip`.
- **Dedicated macOS unit test suite**: Replaced cross-platform desktop tests with `tests/test_macos_monitor.py` covering `Scripts/*.py`, SVG logo 1:1 parity with `Sources/ProviderLogo.swift`, `Resources/Info.plist`, `Resources/AppIcon.icns`, and Swift CommandLineTools compliance.

### Changed
- **Refocused project exclusively on native macOS**: Removed the experimental Python/PySide6 desktop tray implementation (`desktop/`, `windows/`, `linux/`) to keep the codebase lean, native SwiftUI + AppKit, and focused on macOS 14+.
- **Full-size Retina 2x Menu Bar rendering**: Fixed `NSGraphicsContext` initialization order in `Sources/ProviderLogo.swift` (`menuBarImage`) and `Sources/AppDelegate.swift` (`statusDotImage`) so `rep.size` is set prior to creating the graphics context, rendering crisp full-size 14.5pt logos and 8.5pt status dots at `~0.0%` idle CPU.
- **Polished macOS-only CI, Release, docs, and GitHub templates**: Updated `.github/workflows/ci.yml`, `.github/workflows/release.yml`, `README.md`, `README.es.md`, `CONTRIBUTING.md`, and issue/PR templates exclusively for macOS.

## [2.3.0] - 2026-11-24

### Added
- **Official monochrome agent logos**: Normalized 24x24 vector brand marks (`assets/logos/antigravity.svg`, `assets/logos/codex.svg`, `assets/logos/claude.svg`) rendered 1:1 in `Sources/ProviderLogo.swift`.
- **Custom application icon**: Added `Resources/AppIcon.icns` (`CFBundleIconFile=AppIcon`) and bundled it into `AgentMonitor.app`.
- **Project documentation & GitHub templates**: Added `CHANGELOG.md`, `CONTRIBUTING.md`, `.github/ISSUE_TEMPLATE/bug_report.md`, `.github/ISSUE_TEMPLATE/feature_request.md`, and `.github/PULL_REQUEST_TEMPLATE.md`.

### Changed
- Improved macOS Menu Bar contrast (pure white on dark menu bars, pure black on light menu bars) and logo sizing/alignment across the menu bar and popover cards.

## [2.2.0] - 2026-11-24

### Changed
- Replaced two-letter UI provider tags (`AG`, `CX`, `CC`) with scalable monochrome vector logos in the macOS Menu Bar and popover (`Sources/ProviderLogo.swift`).

## [2.1.1] - 2026-11-24

### Fixed
- Fixed macOS menu bar label contrast across light and dark appearances.
- Fixed macOS popover layout spacing and reliable reopen behavior when clicking the status item.

## [2.1.0] - 2026-11-24

### Added
- Zero-terminal macOS release installers (`AgentMonitor-macOS.dmg` and `AgentMonitor-macOS.zip`).
- First-launch self-contained runtime script staging (`Sources/RuntimeSetup.swift`).
- **Start at login** toggle in Settings.

### Fixed
- Fixed macOS popover layout sizing and dynamic height adaptation for enabled providers.

## [2.0.0] - 2026-11-24

### Added
- Automated GitHub Actions CI & Release workflows, expanded multi-provider hook/quota support, and unit test coverage building on the initial macOS SwiftUI + AppKit release (`Sources/*.swift` + `Scripts/*.py`).
