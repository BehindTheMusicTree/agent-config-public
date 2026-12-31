# Changelog

GitHub Releases are published through the shared release-tag workflow after repository
validation, replacing the separate tag-triggered publisher. A required check enforces
conventional PR titles, and Release Please maintains versioned entries from those titles.

## [11.4.1](https://github.com/BehindTheMusicTree/agent-config-public/compare/v11.4.0...v11.4.1) (2026-12-31)


### Bug Fixes

* **pi:** retry a sync reload refused when a response starts ([#512](https://github.com/BehindTheMusicTree/agent-config-public/issues/512)) ([1ab0214](https://github.com/BehindTheMusicTree/agent-config-public/commit/1ab02142d908a260b636385cb31fb70f3f2e104f))

## [11.4.0](https://github.com/BehindTheMusicTree/agent-config-public/compare/v11.3.0...v11.4.0) (2026-12-30)


### Features

* **pi:** refuse raw gh pr create and open PRs through a checked script ([#506](https://github.com/BehindTheMusicTree/agent-config-public/issues/506)) ([c0d6e25](https://github.com/BehindTheMusicTree/agent-config-public/commit/c0d6e25474a3dfe42bab516997c98633a897f62a))

## [11.3.0](https://github.com/BehindTheMusicTree/agent-config-public/compare/v11.2.0...v11.3.0) (2026-12-30)


### Features

* **pi:** manage Pi retry delays from a source settings file ([#503](https://github.com/BehindTheMusicTree/agent-config-public/issues/503)) ([fd8efa0](https://github.com/BehindTheMusicTree/agent-config-public/commit/fd8efa0829bcbbb3a447dbb766deb3fb28b10208))

## [11.2.0](https://github.com/BehindTheMusicTree/agent-config-public/compare/v11.1.1...v11.2.0) (2026-12-29)


### Features

* **installer:** prune superseded releases after a confirmed migration ([#500](https://github.com/BehindTheMusicTree/agent-config-public/issues/500)) ([bd35d3b](https://github.com/BehindTheMusicTree/agent-config-public/commit/bd35d3b93af96ed01c58ff1cf51eccbeeeac8106))

## [11.1.1](https://github.com/BehindTheMusicTree/agent-config-public/compare/v11.1.0...v11.1.1) (2026-12-29)


### Bug Fixes

* **next-issue:** list interrupted work separately ([#498](https://github.com/BehindTheMusicTree/agent-config-public/issues/498)) ([ec7599b](https://github.com/BehindTheMusicTree/agent-config-public/commit/ec7599b2ed87acb71a70318c9720b41e76a14788))

## [11.1.0](https://github.com/BehindTheMusicTree/agent-config-public/compare/v11.0.0...v11.1.0) (2026-12-29)


### Features

* **installer:** recover stale sessions and lost Pi reload notices ([#495](https://github.com/BehindTheMusicTree/agent-config-public/issues/495)) ([e7b04cb](https://github.com/BehindTheMusicTree/agent-config-public/commit/e7b04cbd0823117107981a4005563aa0b602e959))

## [11.0.0](https://github.com/BehindTheMusicTree/agent-config-public/compare/v10.6.0...v11.0.0) (2026-12-29)


### ⚠ BREAKING CHANGES

* keep Pi routes and review models shared, allow only a timed local boost ([#492](https://github.com/BehindTheMusicTree/agent-config-public/issues/492))

### Features

* keep Pi routes and review models shared, allow only a timed local boost ([#492](https://github.com/BehindTheMusicTree/agent-config-public/issues/492)) ([23fc83a](https://github.com/BehindTheMusicTree/agent-config-public/commit/23fc83a04db428ec405a872431143d7982930900))

## [10.6.0](https://github.com/BehindTheMusicTree/agent-config-public/compare/v10.5.2...v10.6.0) (2026-12-29)


### Features

* **installer:** route managed artifacts through runtime links ([#489](https://github.com/BehindTheMusicTree/agent-config-public/issues/489)) ([c95cd52](https://github.com/BehindTheMusicTree/agent-config-public/commit/c95cd52fdf8b87ab47b787fde0537b29d94a8c96))

## [10.5.2](https://github.com/BehindTheMusicTree/agent-config-public/compare/v10.5.1...v10.5.2) (2026-12-29)


### Bug Fixes

* delete bytecode from a release snapshot before verifying it ([#490](https://github.com/BehindTheMusicTree/agent-config-public/issues/490)) ([4f5aea4](https://github.com/BehindTheMusicTree/agent-config-public/commit/4f5aea49bf97c833a008ea6ad111b97687cc07df))

## [10.5.1](https://github.com/BehindTheMusicTree/agent-config-public/compare/v10.5.0...v10.5.1) (2026-12-29)


### Bug Fixes

* cap Opus and Astra at medium effort unless the user asks for more ([#486](https://github.com/BehindTheMusicTree/agent-config-public/issues/486)) ([5d446dc](https://github.com/BehindTheMusicTree/agent-config-public/commit/5d446dce78d996791ac184ad372904ae6b1958c5))

## [10.5.0](https://github.com/BehindTheMusicTree/agent-config-public/compare/v10.4.0...v10.5.0) (2026-12-29)


### Features

* set Pi's enabled models at installation ([#485](https://github.com/BehindTheMusicTree/agent-config-public/issues/485)) ([385bbcf](https://github.com/BehindTheMusicTree/agent-config-public/commit/385bbcf6ea8e08afb876d0ac422282a6e53420bd))

## [10.4.0](https://github.com/BehindTheMusicTree/agent-config-public/compare/v10.3.5...v10.4.0) (2026-12-29)


### Features

* apply per-model Pi thinking levels at installation ([#483](https://github.com/BehindTheMusicTree/agent-config-public/issues/483)) ([b661dc3](https://github.com/BehindTheMusicTree/agent-config-public/commit/b661dc338e3b9e79be40bd47bece5a82e81ec7d6))

## [10.3.5](https://github.com/BehindTheMusicTree/agent-config-public/compare/v10.3.4...v10.3.5) (2026-12-29)


### Bug Fixes

* **scripts:** signal only the listed process on worktree refresh ([#481](https://github.com/BehindTheMusicTree/agent-config-public/issues/481)) ([79b4c83](https://github.com/BehindTheMusicTree/agent-config-public/commit/79b4c8340dbc82920061875261f48fbc9632e4cf))

## [10.3.4](https://github.com/BehindTheMusicTree/agent-config-public/compare/v10.3.3...v10.3.4) (2026-12-29)


### Bug Fixes

* **scripts:** avoid stopping sibling worktree servers ([#478](https://github.com/BehindTheMusicTree/agent-config-public/issues/478)) ([aa17020](https://github.com/BehindTheMusicTree/agent-config-public/commit/aa170200822576641d0052237002a98beb8c65c8))

## [10.3.3](https://github.com/BehindTheMusicTree/agent-config-public/compare/v10.3.2...v10.3.3) (2026-12-29)


### Bug Fixes

* **clean-repos:** keep worktrees whose path contains a backslash ([#475](https://github.com/BehindTheMusicTree/agent-config-public/issues/475)) ([4e364d2](https://github.com/BehindTheMusicTree/agent-config-public/commit/4e364d2f749674818575727db52dfe1d77a75c99))

## [10.3.2](https://github.com/BehindTheMusicTree/agent-config-public/compare/v10.3.1...v10.3.2) (2026-12-29)


### Bug Fixes

* **clean-repos:** keep live sessions in non-ASCII worktrees ([#470](https://github.com/BehindTheMusicTree/agent-config-public/issues/470)) ([9f79022](https://github.com/BehindTheMusicTree/agent-config-public/commit/9f79022e53b45bd9b9b9040e6a240f6be9266405))

## [10.3.1](https://github.com/BehindTheMusicTree/agent-config-public/compare/v10.3.0...v10.3.1) (2026-12-29)


### Bug Fixes

* **next-issue:** fail on an unknown or renamed --exclude-repo ([#468](https://github.com/BehindTheMusicTree/agent-config-public/issues/468)) ([1741494](https://github.com/BehindTheMusicTree/agent-config-public/commit/1741494d49c46b85c97bce9bdbc9a3a361c73164))

## [10.3.0](https://github.com/BehindTheMusicTree/agent-config-public/compare/v10.2.2...v10.3.0) (2026-12-28)


### Features

* list the issues of a single repository in next-issue ([#462](https://github.com/BehindTheMusicTree/agent-config-public/issues/462)) ([d6d9ee9](https://github.com/BehindTheMusicTree/agent-config-public/commit/d6d9ee9aa969afd686418c78abdefd23224b0db7))


### Bug Fixes

* **clean-repos:** run git under the C locale ([#464](https://github.com/BehindTheMusicTree/agent-config-public/issues/464)) ([7f59f5e](https://github.com/BehindTheMusicTree/agent-config-public/commit/7f59f5e6756716919d54c110cf0d6f3d047e1954))

## [10.2.2](https://github.com/BehindTheMusicTree/agent-config-public/compare/v10.2.1...v10.2.2) (2026-12-28)


### Bug Fixes

* **sync:** remove retired Pi extensions and Kiro hooks ([#455](https://github.com/BehindTheMusicTree/agent-config-public/issues/455)) ([9959673](https://github.com/BehindTheMusicTree/agent-config-public/commit/99596735d1fe33bdf60a79e97858f091c51cea45))

## [10.2.1](https://github.com/BehindTheMusicTree/agent-config-public/compare/v10.2.0...v10.2.1) (2026-12-28)


### Bug Fixes

* **instructions:** change client skills only in their sources ([#452](https://github.com/BehindTheMusicTree/agent-config-public/issues/452)) ([12aaf12](https://github.com/BehindTheMusicTree/agent-config-public/commit/12aaf121112923a1af59322019c7074a0472de7d))

## [10.2.0](https://github.com/BehindTheMusicTree/agent-config-public/compare/v10.1.4...v10.2.0) (2026-12-26)


### Features

* propose the next free issue ([#441](https://github.com/BehindTheMusicTree/agent-config-public/issues/441)) ([19cc95a](https://github.com/BehindTheMusicTree/agent-config-public/commit/19cc95a8700106563bdfcedbd01839bd106e3c44))

## [10.1.4](https://github.com/BehindTheMusicTree/agent-config-public/compare/v10.1.3...v10.1.4) (2026-12-24)


### Bug Fixes

* **sync:** notify open Pi sessions when recording the active profile fails ([#436](https://github.com/BehindTheMusicTree/agent-config-public/issues/436)) ([7ee6d0d](https://github.com/BehindTheMusicTree/agent-config-public/commit/7ee6d0d268851523d7e3b9fb123e843b436f9449))

## [10.1.3](https://github.com/BehindTheMusicTree/agent-config-public/compare/v10.1.2...v10.1.3) (2026-12-24)


### Bug Fixes

* **sync:** stop asking for a manual Pi reload after a release sync ([#433](https://github.com/BehindTheMusicTree/agent-config-public/issues/433)) ([5aba9eb](https://github.com/BehindTheMusicTree/agent-config-public/commit/5aba9eb2ec01bc0981cd26461bde27aa8d93d72a))

## [10.1.2](https://github.com/BehindTheMusicTree/agent-config-public/compare/v10.1.1...v10.1.2) (2026-12-24)


### Bug Fixes

* **pi:** say Pi reloads itself after a sync ([#429](https://github.com/BehindTheMusicTree/agent-config-public/issues/429)) ([0d7856a](https://github.com/BehindTheMusicTree/agent-config-public/commit/0d7856a1292e98d7bb1b2e3f749c1a4e6eb635c0))

## [10.1.1](https://github.com/BehindTheMusicTree/agent-config-public/compare/v10.1.0...v10.1.1) (2026-12-24)


### Bug Fixes

* **pi:** reload handoff sessions after sync ([#427](https://github.com/BehindTheMusicTree/agent-config-public/issues/427)) ([42f8cf8](https://github.com/BehindTheMusicTree/agent-config-public/commit/42f8cf8bf3afd0f84757c2dcd92bd775843e55bc))

## [10.1.0](https://github.com/BehindTheMusicTree/agent-config-public/compare/v10.0.0...v10.1.0) (2026-12-24)


### Features

* **pi:** set boost, routes and review models locally without a release ([#421](https://github.com/BehindTheMusicTree/agent-config-public/issues/421)) ([ed7d18a](https://github.com/BehindTheMusicTree/agent-config-public/commit/ed7d18ab0ef7db46080ba0fd5746f3253414d907))

## [10.0.0](https://github.com/BehindTheMusicTree/agent-config-public/compare/v9.0.3...v10.0.0) (2026-12-24)


### ⚠ BREAKING CHANGES

* **pi:** add max and medium boost modes ([#417](https://github.com/BehindTheMusicTree/agent-config-public/issues/417))

### Features

* **pi:** add max and medium boost modes ([#417](https://github.com/BehindTheMusicTree/agent-config-public/issues/417)) ([bea909b](https://github.com/BehindTheMusicTree/agent-config-public/commit/bea909b1ba36fb0d1f86467936de073383f5831d))

## [9.0.3](https://github.com/BehindTheMusicTree/agent-config-public/compare/v9.0.2...v9.0.3) (2026-12-23)


### Bug Fixes

* **clean-repos:** drop the former agent worktree locations ([#415](https://github.com/BehindTheMusicTree/agent-config-public/issues/415)) ([b7b7c30](https://github.com/BehindTheMusicTree/agent-config-public/commit/b7b7c303b4c990ae96e4d4cee5396b71fb0e22b8))

## [9.0.2](https://github.com/BehindTheMusicTree/agent-config-public/compare/v9.0.1...v9.0.2) (2026-12-23)


### Bug Fixes

* **clean-repos:** keep branches and worktrees mid-rebase or bisect ([#413](https://github.com/BehindTheMusicTree/agent-config-public/issues/413)) ([ef7e785](https://github.com/BehindTheMusicTree/agent-config-public/commit/ef7e78597a5c3100a3c8ba4db34c5a133283a3ac))

## [9.0.1](https://github.com/BehindTheMusicTree/agent-config-public/compare/v9.0.0...v9.0.1) (2026-12-23)


### Bug Fixes

* **clean-repos:** list local branches on a detached main checkout ([#410](https://github.com/BehindTheMusicTree/agent-config-public/issues/410)) ([23dad96](https://github.com/BehindTheMusicTree/agent-config-public/commit/23dad965107aadf6165a5317ff06f15da11492dd))

## [9.0.0](https://github.com/BehindTheMusicTree/agent-config-public/compare/v8.5.0...v9.0.0) (2026-12-23)


### ⚠ BREAKING CHANGES

* remove the Claude Code and Codex CLI leftovers ([#408](https://github.com/BehindTheMusicTree/agent-config-public/issues/408))

### Features

* remove the Claude Code and Codex CLI leftovers ([#408](https://github.com/BehindTheMusicTree/agent-config-public/issues/408)) ([6970bf3](https://github.com/BehindTheMusicTree/agent-config-public/commit/6970bf373715c54f95b590e30844a3d949a01477))

## [8.5.0](https://github.com/BehindTheMusicTree/agent-config-public/compare/v8.4.5...v8.5.0) (2026-12-22)


### Features

* sweep unmarked worktrees whose merged pull request matches ([#405](https://github.com/BehindTheMusicTree/agent-config-public/issues/405)) ([26558fa](https://github.com/BehindTheMusicTree/agent-config-public/commit/26558fae1e8686b0b2df7f7686cdfd982e36b088))

## [8.4.5](https://github.com/BehindTheMusicTree/agent-config-public/compare/v8.4.4...v8.4.5) (2026-12-22)


### Bug Fixes

* **clean-repos:** don't kill a concurrent cleanup run ([#402](https://github.com/BehindTheMusicTree/agent-config-public/issues/402)) ([398be52](https://github.com/BehindTheMusicTree/agent-config-public/commit/398be52c9d5316c77a84038ad19ecb0de23cdc14))

## [8.4.4](https://github.com/BehindTheMusicTree/agent-config-public/compare/v8.4.3...v8.4.4) (2026-12-22)


### Bug Fixes

* **clean-repos:** ignore processes started during the check ([#400](https://github.com/BehindTheMusicTree/agent-config-public/issues/400)) ([a9502a1](https://github.com/BehindTheMusicTree/agent-config-public/commit/a9502a1355a37a83aba2c6879c611587bcfbc718))

## [8.4.3](https://github.com/BehindTheMusicTree/agent-config-public/compare/v8.4.2...v8.4.3) (2026-12-22)


### Bug Fixes

* **pi:** stop the quota failover when the run is aborted during its probes ([#396](https://github.com/BehindTheMusicTree/agent-config-public/issues/396)) ([a985fa4](https://github.com/BehindTheMusicTree/agent-config-public/commit/a985fa4263c9d36713e4c3df2caf6d3bd5d97693))

## [8.4.2](https://github.com/BehindTheMusicTree/agent-config-public/compare/v8.4.1...v8.4.2) (2026-12-22)


### Bug Fixes

* **worktree-reaper:** log skipped checkouts and ignore argv mentions ([#349](https://github.com/BehindTheMusicTree/agent-config-public/issues/349)) ([aed505d](https://github.com/BehindTheMusicTree/agent-config-public/commit/aed505d5d2db4c029f45b95ef8ea47b24c7ef700))

## [8.4.1](https://github.com/BehindTheMusicTree/agent-config-public/compare/v8.4.0...v8.4.1) (2026-12-22)


### Bug Fixes

* **pi:** wait for slow quota probes and report an unread quota ([#391](https://github.com/BehindTheMusicTree/agent-config-public/issues/391)) ([5ba66ca](https://github.com/BehindTheMusicTree/agent-config-public/commit/5ba66ca97753b85c0cb5560f6a0566ad22da82bc))

## [8.4.0](https://github.com/BehindTheMusicTree/agent-config-public/compare/v8.3.3...v8.4.0) (2026-12-22)


### Features

* **installer:** publish a stable runtime link to the active release pair ([#388](https://github.com/BehindTheMusicTree/agent-config-public/issues/388)) ([a99da91](https://github.com/BehindTheMusicTree/agent-config-public/commit/a99da9170ec9e4492c0f1e1ef2075fb0987d0c25))

## [8.3.3](https://github.com/BehindTheMusicTree/agent-config-public/compare/v8.3.2...v8.3.3) (2026-12-22)


### Bug Fixes

* **pi:** offer routed execution phases a handoff only when idle ([#385](https://github.com/BehindTheMusicTree/agent-config-public/issues/385)) ([f12ae7a](https://github.com/BehindTheMusicTree/agent-config-public/commit/f12ae7a67fd14277608dd7f8e292ad190e1c1e59))

## [8.3.2](https://github.com/BehindTheMusicTree/agent-config-public/compare/v8.3.1...v8.3.2) (2026-12-22)


### Bug Fixes

* **pi:** show a 20s countdown on the mid-run handoff offer ([#382](https://github.com/BehindTheMusicTree/agent-config-public/issues/382)) ([65b7561](https://github.com/BehindTheMusicTree/agent-config-public/commit/65b75612dd07cf60cfae20fce69cfefce78c36f2))

## [8.3.1](https://github.com/BehindTheMusicTree/agent-config-public/compare/v8.3.0...v8.3.1) (2026-12-22)


### Bug Fixes

* **instructions:** keep light plans to 3 to 6 lines ([#379](https://github.com/BehindTheMusicTree/agent-config-public/issues/379)) ([90cb204](https://github.com/BehindTheMusicTree/agent-config-public/commit/90cb204a56045d431e8cff69c71415bb6445bf74))

## [8.3.0](https://github.com/BehindTheMusicTree/agent-config-public/compare/v8.2.0...v8.3.0) (2026-12-22)


### Features

* **pi:** support time-limited provider boosts in quota routes ([#376](https://github.com/BehindTheMusicTree/agent-config-public/issues/376)) ([fd8c609](https://github.com/BehindTheMusicTree/agent-config-public/commit/fd8c609b310255818db3f61914957e3c1b65ed6d))

## [8.2.0](https://github.com/BehindTheMusicTree/agent-config-public/compare/v8.1.0...v8.2.0) (2026-12-22)


### Features

* **instructions:** scale plans by light, normal and complex levels ([#371](https://github.com/BehindTheMusicTree/agent-config-public/issues/371)) ([6abcbb0](https://github.com/BehindTheMusicTree/agent-config-public/commit/6abcbb026d329a4fe6351801def89b44ffa53573))

## [8.1.0](https://github.com/BehindTheMusicTree/agent-config-public/compare/v8.0.3...v8.1.0) (2026-12-22)


### Features

* **pr:** run PR skills on the pr-bump-release phase from any model ([#368](https://github.com/BehindTheMusicTree/agent-config-public/issues/368)) ([c9d6793](https://github.com/BehindTheMusicTree/agent-config-public/commit/c9d67931da38f1016133cf9258fde49a3e760a2a))

## [8.0.3](https://github.com/BehindTheMusicTree/agent-config-public/compare/v8.0.2...v8.0.3) (2026-12-20)


### Bug Fixes

* **worktrees:** close env and ANSI-C worktree guard bypasses ([#363](https://github.com/BehindTheMusicTree/agent-config-public/issues/363)) ([268739f](https://github.com/BehindTheMusicTree/agent-config-public/commit/268739f4bb0c5088eaec185039b61355b4d9a68a))

## [8.0.2](https://github.com/BehindTheMusicTree/agent-config-public/compare/v8.0.1...v8.0.2) (2026-12-20)


### Bug Fixes

* **worktrees:** close guard bypasses for env -S, grouped env options, ANSI-C and double-quote continuations ([#358](https://github.com/BehindTheMusicTree/agent-config-public/issues/358)) ([0478211](https://github.com/BehindTheMusicTree/agent-config-public/commit/047821125b96e207b283958259039289096bd90a))

## [8.0.1](https://github.com/BehindTheMusicTree/agent-config-public/compare/v8.0.0...v8.0.1) (2026-12-20)


### Bug Fixes

* **worktrees:** block raw worktree add in Pi and flag misplaced ones ([#350](https://github.com/BehindTheMusicTree/agent-config-public/issues/350)) ([ec5c2c1](https://github.com/BehindTheMusicTree/agent-config-public/commit/ec5c2c1b5c04bacf078539ab33a849c1799120d1))

## [8.0.0](https://github.com/BehindTheMusicTree/agent-config-public/compare/v7.0.2...v8.0.0) (2026-12-20)


### ⚠ BREAKING CHANGES

* retire Claude Code and Codex integrations ([#344](https://github.com/BehindTheMusicTree/agent-config-public/issues/344))

### Features

* retire Claude Code and Codex integrations ([#344](https://github.com/BehindTheMusicTree/agent-config-public/issues/344)) ([51d893c](https://github.com/BehindTheMusicTree/agent-config-public/commit/51d893cd2901f173842037369e1862bc6e76ff9b))

## [7.0.2](https://github.com/BehindTheMusicTree/agent-config-public/compare/v7.0.1...v7.0.2) (2026-12-19)


### Bug Fixes

* **handoff:** qualify issues and PRs from other repositories in recaps ([#341](https://github.com/BehindTheMusicTree/agent-config-public/issues/341)) ([0c9b99c](https://github.com/BehindTheMusicTree/agent-config-public/commit/0c9b99c6de26f1b5ccd36ab38d06946f771adab4))

## [7.0.1](https://github.com/BehindTheMusicTree/agent-config-public/compare/v7.0.0...v7.0.1) (2026-12-18)


### Bug Fixes

* **create-pr:** create follow-up issues with the prescribed type ([#339](https://github.com/BehindTheMusicTree/agent-config-public/issues/339)) ([f539f3f](https://github.com/BehindTheMusicTree/agent-config-public/commit/f539f3fd090a4c96a8fb4c97d7da00b73e189c60))

## [7.0.0](https://github.com/BehindTheMusicTree/agent-config-public/compare/v6.30.4...v7.0.0) (2026-12-18)


### ⚠ BREAKING CHANGES

* use one .worktrees directory for every agent client ([#337](https://github.com/BehindTheMusicTree/agent-config-public/issues/337))

### Features

* use one .worktrees directory for every agent client ([#337](https://github.com/BehindTheMusicTree/agent-config-public/issues/337)) ([820f2a8](https://github.com/BehindTheMusicTree/agent-config-public/commit/820f2a8e52c494a4b38533c188fb0122377d2abb))

## [6.30.4](https://github.com/BehindTheMusicTree/agent-config-public/compare/v6.30.3...v6.30.4) (2026-12-18)


### Bug Fixes

* **adapters:** retry the fresh reviewer once on a transient error ([#334](https://github.com/BehindTheMusicTree/agent-config-public/issues/334)) ([2721fd7](https://github.com/BehindTheMusicTree/agent-config-public/commit/2721fd7b67528a65af87629bf49dcd83a3490ed4))

## [6.30.3](https://github.com/BehindTheMusicTree/agent-config-public/compare/v6.30.2...v6.30.3) (2026-12-18)


### Bug Fixes

* **pi:** ignore a deleted session directory at session start ([#332](https://github.com/BehindTheMusicTree/agent-config-public/issues/332)) ([a02c6fa](https://github.com/BehindTheMusicTree/agent-config-public/commit/a02c6fae00d63272603980d4ef825772ae02fd90))

## [6.30.2](https://github.com/BehindTheMusicTree/agent-config-public/compare/v6.30.1...v6.30.2) (2026-12-18)


### Bug Fixes

* **clean-repos:** keep worktrees an idle Pi session holds open ([#329](https://github.com/BehindTheMusicTree/agent-config-public/issues/329)) ([ba36feb](https://github.com/BehindTheMusicTree/agent-config-public/commit/ba36febc9275f2e420de1a22947b374130152c65))

## [6.30.1](https://github.com/BehindTheMusicTree/agent-config-public/compare/v6.30.0...v6.30.1) (2026-12-18)


### Bug Fixes

* **graphify:** never move a live refresh lock during reclaim ([#325](https://github.com/BehindTheMusicTree/agent-config-public/issues/325)) ([554eb51](https://github.com/BehindTheMusicTree/agent-config-public/commit/554eb514352c8720e71d5934773ebfad197071a0))

## [6.30.0](https://github.com/BehindTheMusicTree/agent-config-public/compare/v6.29.0...v6.30.0) (2026-12-17)


### Features

* **sync:** manage the graphify Kiro steering file with the skill ([#320](https://github.com/BehindTheMusicTree/agent-config-public/issues/320)) ([2934602](https://github.com/BehindTheMusicTree/agent-config-public/commit/29346028d585f8788d7856328d49996b605ca6cd))

## [6.29.0](https://github.com/BehindTheMusicTree/agent-config-public/compare/v6.28.5...v6.29.0) (2026-12-17)


### Features

* **sync:** alert on failed or incomplete skill synchronization ([#318](https://github.com/BehindTheMusicTree/agent-config-public/issues/318)) ([5ff8a7f](https://github.com/BehindTheMusicTree/agent-config-public/commit/5ff8a7f3e9322234495b5b3b180067b16023fa7b))

## [6.28.5](https://github.com/BehindTheMusicTree/agent-config-public/compare/v6.28.4...v6.28.5) (2026-12-17)


### Bug Fixes

* **clean-repos:** keep worktrees of pi and kiro sessions ([#316](https://github.com/BehindTheMusicTree/agent-config-public/issues/316)) ([80afd7e](https://github.com/BehindTheMusicTree/agent-config-public/commit/80afd7e6c82d168f1122d6ffc0b0782cbffc2cba))

## [6.28.4](https://github.com/BehindTheMusicTree/agent-config-public/compare/v6.28.3...v6.28.4) (2026-12-17)


### Bug Fixes

* **sync:** install graphify skill for every synchronized agent ([#314](https://github.com/BehindTheMusicTree/agent-config-public/issues/314)) ([9faac00](https://github.com/BehindTheMusicTree/agent-config-public/commit/9faac0052d9abe32fe2f9acc959bd6eba545442e))

## [6.28.3](https://github.com/BehindTheMusicTree/agent-config-public/compare/v6.28.2...v6.28.3) (2026-12-17)


### Bug Fixes

* **sync:** synchronize Pi and Kiro by default ([#311](https://github.com/BehindTheMusicTree/agent-config-public/issues/311)) ([2760dbf](https://github.com/BehindTheMusicTree/agent-config-public/commit/2760dbf972185b9a07c6f9323013697af35a0171))

## [6.28.2](https://github.com/BehindTheMusicTree/agent-config-public/compare/v6.28.1...v6.28.2) (2026-12-17)


### Bug Fixes

* **graphify:** wait for live builds and index branches on refresh ([#306](https://github.com/BehindTheMusicTree/agent-config-public/issues/306)) ([a631ada](https://github.com/BehindTheMusicTree/agent-config-public/commit/a631adacad16c8db6cf3cd93af23dcf8e9f1a7d3))

## [6.28.1](https://github.com/BehindTheMusicTree/agent-config-public/compare/v6.28.0...v6.28.1) (2026-12-16)


### Bug Fixes

* **graphify:** announce graphs only when fresh for the checkout ([#302](https://github.com/BehindTheMusicTree/agent-config-public/issues/302)) ([b554a2b](https://github.com/BehindTheMusicTree/agent-config-public/commit/b554a2b0061bab61b01769fe0ba786bc4fc66806))

## [6.28.0](https://github.com/BehindTheMusicTree/agent-config-public/compare/v6.27.1...v6.28.0) (2026-12-16)


### Features

* **pi:** route the pr-bump-release phase by subscription quota ([#300](https://github.com/BehindTheMusicTree/agent-config-public/issues/300)) ([ca4d5dd](https://github.com/BehindTheMusicTree/agent-config-public/commit/ca4d5dde978e6cb71a252a94848134c19345c9a5))

## [6.27.1](https://github.com/BehindTheMusicTree/agent-config-public/compare/v6.27.0...v6.27.1) (2026-12-16)


### Bug Fixes

* **pi:** route the diag phase by subscription quota ([#298](https://github.com/BehindTheMusicTree/agent-config-public/issues/298)) ([6f41c14](https://github.com/BehindTheMusicTree/agent-config-public/commit/6f41c1451710d63f00f5cc95d273bc9c67bb54ac))

## [6.27.0](https://github.com/BehindTheMusicTree/agent-config-public/compare/v6.26.0...v6.27.0) (2026-12-16)


### Features

* reload open Pi sessions after a sync changes Pi files ([#296](https://github.com/BehindTheMusicTree/agent-config-public/issues/296)) ([d914cd6](https://github.com/BehindTheMusicTree/agent-config-public/commit/d914cd6c27aeaf72936d55a4abffd4e3200e3bb3))

## [6.26.0](https://github.com/BehindTheMusicTree/agent-config-public/compare/v6.25.2...v6.26.0) (2026-12-16)


### Features

* limit opus and astra models to medium effort ([#292](https://github.com/BehindTheMusicTree/agent-config-public/issues/292)) ([e4c179c](https://github.com/BehindTheMusicTree/agent-config-public/commit/e4c179c3c6137cb471951ed26a8c06a4673901e3))

## [6.25.2](https://github.com/BehindTheMusicTree/agent-config-public/compare/v6.25.1...v6.25.2) (2026-12-16)


### Bug Fixes

* never boot out a launchd job loaded from another file ([#289](https://github.com/BehindTheMusicTree/agent-config-public/issues/289)) ([c5c7757](https://github.com/BehindTheMusicTree/agent-config-public/commit/c5c7757a5407fd659dcdbf55451f4bb612108243))

## [6.25.1](https://github.com/BehindTheMusicTree/agent-config-public/compare/v6.25.0...v6.25.1) (2026-12-15)


### Bug Fixes

* keep automatic compaction behind the handoff in Kiro and Pi ([#276](https://github.com/BehindTheMusicTree/agent-config-public/issues/276)) ([139f1db](https://github.com/BehindTheMusicTree/agent-config-public/commit/139f1dbda4758189dd2b7113cb7cb39f6c1fb7fb))

## [6.25.0](https://github.com/BehindTheMusicTree/agent-config-public/compare/v6.24.0...v6.25.0) (2026-12-15)


### Features

* **pi:** route phase models by subscription quota ([#285](https://github.com/BehindTheMusicTree/agent-config-public/issues/285)) ([3fbe1c2](https://github.com/BehindTheMusicTree/agent-config-public/commit/3fbe1c281dc8f88a891b7733885a13f244a6391c))

## [6.24.0](https://github.com/BehindTheMusicTree/agent-config-public/compare/v6.23.1...v6.24.0) (2026-12-15)


### Features

* **handoff:** cue structural graph lookups in Pi recaps ([#282](https://github.com/BehindTheMusicTree/agent-config-public/issues/282)) ([409575e](https://github.com/BehindTheMusicTree/agent-config-public/commit/409575e5930277c616566b84da3cf8e0f3bbc36b))

## [6.23.1](https://github.com/BehindTheMusicTree/agent-config-public/compare/v6.23.0...v6.23.1) (2026-12-15)


### Bug Fixes

* **handoff:** make the Pi handoff independent of prose ([#278](https://github.com/BehindTheMusicTree/agent-config-public/issues/278)) ([6b8ba78](https://github.com/BehindTheMusicTree/agent-config-public/commit/6b8ba784b07ae14996df2d0a59ef17c339ad4fb9))

## [6.23.0](https://github.com/BehindTheMusicTree/agent-config-public/compare/v6.22.0...v6.23.0) (2026-12-15)


### Features

* honor an explicit Pi model in the phase model tool ([#274](https://github.com/BehindTheMusicTree/agent-config-public/issues/274)) ([9d50be6](https://github.com/BehindTheMusicTree/agent-config-public/commit/9d50be6cac4bfca6cc748b7aa70bd905ea939791))

## [6.22.0](https://github.com/BehindTheMusicTree/agent-config-public/compare/v6.21.1...v6.22.0) (2026-12-15)


### Features

* require Pi packages declared by a source ([#272](https://github.com/BehindTheMusicTree/agent-config-public/issues/272)) ([dcf5695](https://github.com/BehindTheMusicTree/agent-config-public/commit/dcf5695beee4a037430806cfceff18e877d8561d))

## [6.21.1](https://github.com/BehindTheMusicTree/agent-config-public/compare/v6.21.0...v6.21.1) (2026-12-15)


### Bug Fixes

* **scripts:** stop installers writing bytecode into release snapshots ([#266](https://github.com/BehindTheMusicTree/agent-config-public/issues/266)) ([5c91bca](https://github.com/BehindTheMusicTree/agent-config-public/commit/5c91bcaa91d73503d4ff2617133719a6f05d37ba))

## [6.21.0](https://github.com/BehindTheMusicTree/agent-config-public/compare/v6.20.0...v6.21.0) (2026-12-15)


### Features

* run Kiro's fresh reviewer as a separate process ([#263](https://github.com/BehindTheMusicTree/agent-config-public/issues/263)) ([6421efb](https://github.com/BehindTheMusicTree/agent-config-public/commit/6421efbe0d6918bfc1ca656407a98c7c26442f49))

## [6.20.0](https://github.com/BehindTheMusicTree/agent-config-public/compare/v6.19.0...v6.20.0) (2026-12-12)


### Features

* store plans and handoff recaps outside .git ([#261](https://github.com/BehindTheMusicTree/agent-config-public/issues/261)) ([220dc26](https://github.com/BehindTheMusicTree/agent-config-public/commit/220dc26602828011a661fe9af352becee7528162))

## [6.19.0](https://github.com/BehindTheMusicTree/agent-config-public/compare/v6.18.6...v6.19.0) (2026-12-12)


### Features

* **kiro:** hand off instead of the first automatic compaction ([#259](https://github.com/BehindTheMusicTree/agent-config-public/issues/259)) ([70abe3c](https://github.com/BehindTheMusicTree/agent-config-public/commit/70abe3cbaec03fe14769abbce61cec7144638842))

## [6.18.6](https://github.com/BehindTheMusicTree/agent-config-public/compare/v6.18.5...v6.18.6) (2026-12-11)


### Bug Fixes

* **pi-extension:** limit graphify refresh launches per repository ([#256](https://github.com/BehindTheMusicTree/agent-config-public/issues/256)) ([4c81147](https://github.com/BehindTheMusicTree/agent-config-public/commit/4c811479fba5104183788226c04413c9786ba402))

## [6.18.5](https://github.com/BehindTheMusicTree/agent-config-public/compare/v6.18.4...v6.18.5) (2026-12-10)


### Bug Fixes

* **pi-extension:** read the Handoff models table from the active profile ([#254](https://github.com/BehindTheMusicTree/agent-config-public/issues/254)) ([b148cf6](https://github.com/BehindTheMusicTree/agent-config-public/commit/b148cf68e30a9e6c0efec055886eba29cc20af50))

## [6.18.4](https://github.com/BehindTheMusicTree/agent-config-public/compare/v6.18.3...v6.18.4) (2026-12-10)


### Bug Fixes

* **project-agents:** reject symlinked adapters and directories ([#251](https://github.com/BehindTheMusicTree/agent-config-public/issues/251)) ([6ce16a6](https://github.com/BehindTheMusicTree/agent-config-public/commit/6ce16a609a0f69e4a838661959e1832075eb4250))

## [6.18.3](https://github.com/BehindTheMusicTree/agent-config-public/compare/v6.18.2...v6.18.3) (2026-12-10)


### Bug Fixes

* **handoff:** name the Pi model in launch lines and log aborted recaps ([#249](https://github.com/BehindTheMusicTree/agent-config-public/issues/249)) ([6a4045b](https://github.com/BehindTheMusicTree/agent-config-public/commit/6a4045bb1218cd58f61be8fc9093a772ede34d07))

## [6.18.2](https://github.com/BehindTheMusicTree/agent-config-public/compare/v6.18.1...v6.18.2) (2026-12-10)


### Bug Fixes

* **pr-context:** report release_please for existing PRs ([#247](https://github.com/BehindTheMusicTree/agent-config-public/issues/247)) ([c694615](https://github.com/BehindTheMusicTree/agent-config-public/commit/c69461587f9398d9dda839328bfbfba4bd38ec64))

## [6.18.1](https://github.com/BehindTheMusicTree/agent-config-public/compare/v6.18.0...v6.18.1) (2026-12-10)


### Bug Fixes

* **create-pr-and-fix-ci:** allow three re-reviews per push ([#245](https://github.com/BehindTheMusicTree/agent-config-public/issues/245)) ([46787fa](https://github.com/BehindTheMusicTree/agent-config-public/commit/46787fa8ff0678bc61989379084578da5e49a59a))

## [6.18.0](https://github.com/BehindTheMusicTree/agent-config-public/compare/v6.17.0...v6.18.0) (2026-12-10)


### Features

* **pi:** offer an automatic handoff above the context threshold ([#237](https://github.com/BehindTheMusicTree/agent-config-public/issues/237)) ([be7bcaa](https://github.com/BehindTheMusicTree/agent-config-public/commit/be7bcaad9627cdadf980062bc41e58e44572cfa3))

## [6.17.0](https://github.com/BehindTheMusicTree/agent-config-public/compare/v6.16.0...v6.17.0) (2026-12-10)


### Features

* steer graphify from investigation steps instead of search notes ([#241](https://github.com/BehindTheMusicTree/agent-config-public/issues/241)) ([30d7ac3](https://github.com/BehindTheMusicTree/agent-config-public/commit/30d7ac3343a0a5c2bf6272944997441c4e93f490))

## [6.16.0](https://github.com/BehindTheMusicTree/agent-config-public/compare/v6.15.1...v6.16.0) (2026-12-10)


### Features

* steer Pi sessions to graphify graphs ([#234](https://github.com/BehindTheMusicTree/agent-config-public/issues/234)) ([f114e62](https://github.com/BehindTheMusicTree/agent-config-public/commit/f114e62cd5ca90313538ae4017ca9ebf788c273b))

## [6.15.1](https://github.com/BehindTheMusicTree/agent-config-public/compare/v6.15.0...v6.15.1) (2026-12-09)


### Bug Fixes

* **new-worktree:** roll back a failed worktree add ([#232](https://github.com/BehindTheMusicTree/agent-config-public/issues/232)) ([09bac3b](https://github.com/BehindTheMusicTree/agent-config-public/commit/09bac3b270def52f25d54ee9bfe2f0fdac075c87))

## [6.15.0](https://github.com/BehindTheMusicTree/agent-config-public/compare/v6.14.1...v6.15.0) (2026-12-09)


### Features

* **create-pr:** open consumer bumps after a library release ([#228](https://github.com/BehindTheMusicTree/agent-config-public/issues/228)) ([11c8403](https://github.com/BehindTheMusicTree/agent-config-public/commit/11c84036d6727f95618f9d1766ee41a56b959680))

## [6.14.1](https://github.com/BehindTheMusicTree/agent-config-public/compare/v6.14.0...v6.14.1) (2026-12-09)


### Bug Fixes

* **new-worktree:** install requirements files and lint from the venv ([#226](https://github.com/BehindTheMusicTree/agent-config-public/issues/226)) ([e9b07ed](https://github.com/BehindTheMusicTree/agent-config-public/commit/e9b07ede1af84f17d4dea25e28d005f32dddc687))

## [6.14.0](https://github.com/BehindTheMusicTree/agent-config-public/compare/v6.13.3...v6.14.0) (2026-12-09)


### Features

* **validate:** accept a non-packaged evaluations/ directory ([#224](https://github.com/BehindTheMusicTree/agent-config-public/issues/224)) ([254be74](https://github.com/BehindTheMusicTree/agent-config-public/commit/254be74509cd1f5a2b1fae685ef2824070c2552f))

## [6.13.3](https://github.com/BehindTheMusicTree/agent-config-public/compare/v6.13.2...v6.13.3) (2026-12-09)


### Bug Fixes

* **handoff:** fix quoting in launch and recap write commands ([#222](https://github.com/BehindTheMusicTree/agent-config-public/issues/222)) ([77692f4](https://github.com/BehindTheMusicTree/agent-config-public/commit/77692f47eddc5cd20ebf695ac6d6146695a5958a))

## [6.13.2](https://github.com/BehindTheMusicTree/agent-config-public/compare/v6.13.1...v6.13.2) (2026-12-09)


### Bug Fixes

* **handoff:** keep the runtime and the model's own effort on override ([#220](https://github.com/BehindTheMusicTree/agent-config-public/issues/220)) ([1f01cc0](https://github.com/BehindTheMusicTree/agent-config-public/commit/1f01cc04d93e6056547395a7650f5379ea863260))

## [6.13.1](https://github.com/BehindTheMusicTree/agent-config-public/compare/v6.13.0...v6.13.1) (2026-12-09)


### Bug Fixes

* **compaction:** require Pi windows for handoff and review models ([#218](https://github.com/BehindTheMusicTree/agent-config-public/issues/218)) ([5c91241](https://github.com/BehindTheMusicTree/agent-config-public/commit/5c912410d519fa1ad57399a94f1f500b06eb883d))

## [6.13.0](https://github.com/BehindTheMusicTree/agent-config-public/compare/v6.12.1...v6.13.0) (2026-12-08)


### Features

* **create-pr:** carry plan steps left after merge to an open issue ([#214](https://github.com/BehindTheMusicTree/agent-config-public/issues/214)) ([8e8fff0](https://github.com/BehindTheMusicTree/agent-config-public/commit/8e8fff09b2f692d1c555df9246edb6ad12cd2404))

## [6.12.1](https://github.com/BehindTheMusicTree/agent-config-public/compare/v6.12.0...v6.12.1) (2026-12-08)


### Bug Fixes

* **create-pr:** apply Fix model tier when the implement effort differs ([#212](https://github.com/BehindTheMusicTree/agent-config-public/issues/212)) ([78622c4](https://github.com/BehindTheMusicTree/agent-config-public/commit/78622c47cdb0e6aa25f855705e94de1de4cc2b34))

## [6.12.0](https://github.com/BehindTheMusicTree/agent-config-public/compare/v6.11.0...v6.12.0) (2026-12-08)


### Features

* **handoff:** add plan-complex, haiku tier and a PR fix model guard ([#209](https://github.com/BehindTheMusicTree/agent-config-public/issues/209)) ([034f298](https://github.com/BehindTheMusicTree/agent-config-public/commit/034f2984f74c26f3997f97e4cc4d7fd91dd02dae))

## [6.11.0](https://github.com/BehindTheMusicTree/agent-config-public/compare/v6.10.0...v6.11.0) (2026-12-08)


### Features

* **create-pr:** derive, coordinate and review Deployment notes ([#207](https://github.com/BehindTheMusicTree/agent-config-public/issues/207)) ([0c3c9f0](https://github.com/BehindTheMusicTree/agent-config-public/commit/0c3c9f0a133f10a76a5dcca83d2534a04d7dd4c5))

## [6.10.0](https://github.com/BehindTheMusicTree/agent-config-public/compare/v6.9.0...v6.10.0) (2026-12-08)


### Features

* **permissions:** sync managed Bash rules to Codex execpolicy ([#204](https://github.com/BehindTheMusicTree/agent-config-public/issues/204)) ([b7281b2](https://github.com/BehindTheMusicTree/agent-config-public/commit/b7281b287a346c7e4e94f2c1a2018e6e379bdf4a))

## [6.9.0](https://github.com/BehindTheMusicTree/agent-config-public/compare/v6.8.2...v6.9.0) (2026-12-07)


### Features

* **review:** choose reviewer model and effort from a matrix ([#202](https://github.com/BehindTheMusicTree/agent-config-public/issues/202)) ([7c539c6](https://github.com/BehindTheMusicTree/agent-config-public/commit/7c539c6bc1fbc28fbb1e32828718a4185846cdf3))

## [6.8.2](https://github.com/BehindTheMusicTree/agent-config-public/compare/v6.8.1...v6.8.2) (2026-12-07)


### Bug Fixes

* **pi:** run fresh reviewers as a separate Pi process ([#200](https://github.com/BehindTheMusicTree/agent-config-public/issues/200)) ([a35e16a](https://github.com/BehindTheMusicTree/agent-config-public/commit/a35e16ae8eca66f445d1eb3853adb49e9c04f051))

## [6.8.1](https://github.com/BehindTheMusicTree/agent-config-public/compare/v6.8.0...v6.8.1) (2026-12-07)


### Bug Fixes

* steer agents to graphify explain/path and exclude noise from graphs ([#198](https://github.com/BehindTheMusicTree/agent-config-public/issues/198)) ([ff12b59](https://github.com/BehindTheMusicTree/agent-config-public/commit/ff12b59da36e73c24a8f931cb443bc068459fedf))

## [6.8.0](https://github.com/BehindTheMusicTree/agent-config-public/compare/v6.7.1...v6.8.0) (2026-12-07)


### Features

* keep graphify graphs fresh in Pi ([#196](https://github.com/BehindTheMusicTree/agent-config-public/issues/196)) ([73d32ac](https://github.com/BehindTheMusicTree/agent-config-public/commit/73d32ac2bbc21c6cbd2161144c7e0166c995c51a))

## [6.7.1](https://github.com/BehindTheMusicTree/agent-config-public/compare/v6.7.0...v6.7.1) (2026-12-06)


### Bug Fixes

* **pr:** standardize draft, changelog, and intent handling ([#194](https://github.com/BehindTheMusicTree/agent-config-public/issues/194)) ([aaafb4f](https://github.com/BehindTheMusicTree/agent-config-public/commit/aaafb4f02b0df0c692579676d1a76635e8f6f372))

## [6.7.0](https://github.com/BehindTheMusicTree/agent-config-public/compare/v6.6.0...v6.7.0) (2026-12-06)


### Features

* **workflow:** offer context handoffs in Pi ([#192](https://github.com/BehindTheMusicTree/agent-config-public/issues/192)) ([a096d8d](https://github.com/BehindTheMusicTree/agent-config-public/commit/a096d8df884c36ed4af9d6dd13f3c2b298c41e12))

## [6.6.0](https://github.com/BehindTheMusicTree/agent-config-public/compare/v6.5.0...v6.6.0) (2026-12-05)


### Features

* **create-pr-and-fix-ci:** offer a handoff or a cheaper model when context is large ([#181](https://github.com/BehindTheMusicTree/agent-config-public/issues/181)) ([35a04c3](https://github.com/BehindTheMusicTree/agent-config-public/commit/35a04c32e697195da2e01d4fe73fc74ce2bdddc3))

## [6.5.0](https://github.com/BehindTheMusicTree/agent-config-public/compare/v6.4.0...v6.5.0) (2026-12-05)


### Features

* **compaction:** manage the Kiro threshold from the canonical policy ([#189](https://github.com/BehindTheMusicTree/agent-config-public/issues/189)) ([dce65db](https://github.com/BehindTheMusicTree/agent-config-public/commit/dce65db587abc8013da9838ac14d92d75c59e0b9))

## [6.4.0](https://github.com/BehindTheMusicTree/agent-config-public/compare/v6.3.0...v6.4.0) (2026-12-05)


### Features

* manage compaction targets and windows from one canonical policy ([#187](https://github.com/BehindTheMusicTree/agent-config-public/issues/187)) ([8d17359](https://github.com/BehindTheMusicTree/agent-config-public/commit/8d17359804f5f1b252c9b2ceefa75b880b18056f))

## [6.3.0](https://github.com/BehindTheMusicTree/agent-config-public/compare/v6.2.0...v6.3.0) (2026-12-05)


### Features

* **handoff:** support native Pi and Kiro sessions ([#185](https://github.com/BehindTheMusicTree/agent-config-public/issues/185)) ([8f19ec2](https://github.com/BehindTheMusicTree/agent-config-public/commit/8f19ec2e3d152456954211971d650611d83320fd))

## [6.2.0](https://github.com/BehindTheMusicTree/agent-config-public/compare/v6.1.0...v6.2.0) (2026-12-05)


### Features

* add Kiro CLI target ([#182](https://github.com/BehindTheMusicTree/agent-config-public/issues/182)) ([6038f79](https://github.com/BehindTheMusicTree/agent-config-public/commit/6038f7952c33e0b31969599871d9b9f1f862ab1d))
* add Pi target ([#183](https://github.com/BehindTheMusicTree/agent-config-public/issues/183)) ([6a2a7f3](https://github.com/BehindTheMusicTree/agent-config-public/commit/6a2a7f382d4e82e5346d98ec881409b36520ef5d))

## [6.1.0](https://github.com/BehindTheMusicTree/agent-config-public/compare/v6.0.2...v6.1.0) (2026-12-04)


### Features

* **instructions:** guide implementation-ready plans ([#179](https://github.com/BehindTheMusicTree/agent-config-public/issues/179)) ([1c88727](https://github.com/BehindTheMusicTree/agent-config-public/commit/1c8872725fe196b843a4c9a9306696ad4cf292f5))

## [6.0.2](https://github.com/BehindTheMusicTree/agent-config-public/compare/v6.0.1...v6.0.2) (2026-12-04)


### Bug Fixes

* **validate:** keep bytecode out of release snapshots ([#177](https://github.com/BehindTheMusicTree/agent-config-public/issues/177)) ([0c315ac](https://github.com/BehindTheMusicTree/agent-config-public/commit/0c315aca9e2048a29105779e1c17b9643bc39aef))

## [6.0.1](https://github.com/BehindTheMusicTree/agent-config-public/compare/v6.0.0...v6.0.1) (2026-12-04)


### Bug Fixes

* **create-pr:** add shared-issue checks after opening the PR and report them ([#175](https://github.com/BehindTheMusicTree/agent-config-public/issues/175)) ([ad352c7](https://github.com/BehindTheMusicTree/agent-config-public/commit/ad352c75d12cb69b37a0f9909ea20e20426b16ea))

## [6.0.0](https://github.com/BehindTheMusicTree/agent-config-public/compare/v5.0.4...v6.0.0) (2026-12-03)


### ⚠ BREAKING CHANGES

* **project-rules:** drop the generated-rules manifest and share scoped-rule rendering ([#171](https://github.com/BehindTheMusicTree/agent-config-public/issues/171))

### Bug Fixes

* **project-rules:** drop the generated-rules manifest and share scoped-rule rendering ([#171](https://github.com/BehindTheMusicTree/agent-config-public/issues/171)) ([9a1667d](https://github.com/BehindTheMusicTree/agent-config-public/commit/9a1667d2c77056d001f75953e774dce212d3bdf8))

## [5.0.4](https://github.com/BehindTheMusicTree/agent-config-public/compare/v5.0.3...v5.0.4) (2026-12-03)


### Bug Fixes

* **worktree-reaper:** log merged worktrees kept while in use ([#168](https://github.com/BehindTheMusicTree/agent-config-public/issues/168)) ([1e1a171](https://github.com/BehindTheMusicTree/agent-config-public/commit/1e1a171dacb3d282e6d67f7a062a471299d2cae7))

## [5.0.3](https://github.com/BehindTheMusicTree/agent-config-public/compare/v5.0.2...v5.0.3) (2026-12-03)


### Bug Fixes

* **workflows:** check PR state before treating it as stuck ([#166](https://github.com/BehindTheMusicTree/agent-config-public/issues/166)) ([e220136](https://github.com/BehindTheMusicTree/agent-config-public/commit/e220136c4345fc3a5fa360fe0360171b803bdf78))

## [5.0.2](https://github.com/BehindTheMusicTree/agent-config-public/compare/v5.0.1...v5.0.2) (2026-12-03)


### Bug Fixes

* **create-pr:** read the routed issue rule before choosing Closes or Refs ([#164](https://github.com/BehindTheMusicTree/agent-config-public/issues/164)) ([6cc1c59](https://github.com/BehindTheMusicTree/agent-config-public/commit/6cc1c596893613a2e40fdade84fa04c3b56779b2))

## [5.0.1](https://github.com/BehindTheMusicTree/agent-config-public/compare/v5.0.0...v5.0.1) (2026-12-03)


### Bug Fixes

* **create-pr-and-fix-ci:** keep .agent-tmp in place at workflow end ([#162](https://github.com/BehindTheMusicTree/agent-config-public/issues/162)) ([79210b1](https://github.com/BehindTheMusicTree/agent-config-public/commit/79210b126680257baab144eef0f528259efb5cf5))

## [5.0.0](https://github.com/BehindTheMusicTree/agent-config-public/compare/v4.0.2...v5.0.0) (2026-12-03)


### ⚠ BREAKING CHANGES

* replace the per-worktree reaper with a periodic launchd sweep ([#160](https://github.com/BehindTheMusicTree/agent-config-public/issues/160))

### Features

* replace the per-worktree reaper with a periodic launchd sweep ([#160](https://github.com/BehindTheMusicTree/agent-config-public/issues/160)) ([143c300](https://github.com/BehindTheMusicTree/agent-config-public/commit/143c300d313ddcdca1619f747ca3067731eb2dcb))

## [4.0.2](https://github.com/BehindTheMusicTree/agent-config-public/compare/v4.0.1...v4.0.2) (2026-12-03)


### Bug Fixes

* **create-pr:** defer run checks to a project's shared checks issue ([#158](https://github.com/BehindTheMusicTree/agent-config-public/issues/158)) ([028e068](https://github.com/BehindTheMusicTree/agent-config-public/commit/028e06831115896493248e7ddfa3a9ed8117afe5))

## [4.0.1](https://github.com/BehindTheMusicTree/agent-config-public/compare/v4.0.0...v4.0.1) (2026-12-02)


### Bug Fixes

* **worktree-reaper:** match worktrees listed before the last one ([#154](https://github.com/BehindTheMusicTree/agent-config-public/issues/154)) ([f418217](https://github.com/BehindTheMusicTree/agent-config-public/commit/f418217e5009fea2fdd4f5b15f366adc4f86f6ad))

## [4.0.0](https://github.com/BehindTheMusicTree/agent-config-public/compare/v3.14.2...v4.0.0) (2026-12-02)


### ⚠ BREAKING CHANGES

* replace cleanup-session with a per-worktree reaper ([#151](https://github.com/BehindTheMusicTree/agent-config-public/issues/151))

### Features

* replace cleanup-session with a per-worktree reaper ([#151](https://github.com/BehindTheMusicTree/agent-config-public/issues/151)) ([d8c5a13](https://github.com/BehindTheMusicTree/agent-config-public/commit/d8c5a1312754ff3dcbcf2aedf8456b5eb4766085))

## [3.14.2](https://github.com/BehindTheMusicTree/agent-config-public/compare/v3.14.1...v3.14.2) (2026-12-02)


### Bug Fixes

* **create-pr:** settle every review finding before auto-merge ([#149](https://github.com/BehindTheMusicTree/agent-config-public/issues/149)) ([d1d4808](https://github.com/BehindTheMusicTree/agent-config-public/commit/d1d4808d9f9652f8579d7c7b5cf5decd0c5fda56))

## [3.14.1](https://github.com/BehindTheMusicTree/agent-config-public/compare/v3.14.0...v3.14.1) (2026-12-02)


### Bug Fixes

* **handoff:** keep concurrent recaps on integration branches apart ([#147](https://github.com/BehindTheMusicTree/agent-config-public/issues/147)) ([ffb8eb7](https://github.com/BehindTheMusicTree/agent-config-public/commit/ffb8eb74a55aea7736d113e4d99b0e25b9db3b4d))

## [3.14.0](https://github.com/BehindTheMusicTree/agent-config-public/compare/v3.13.2...v3.14.0) (2026-12-02)


### Features

* **create-pr:** link issues and separate post-deploy verification ([#145](https://github.com/BehindTheMusicTree/agent-config-public/issues/145)) ([fe7a048](https://github.com/BehindTheMusicTree/agent-config-public/commit/fe7a048fd32b36fc82d81a17c75d073d91d214df))

## [3.13.2](https://github.com/BehindTheMusicTree/agent-config-public/compare/v3.13.1...v3.13.2) (2026-12-01)


### Bug Fixes

* **create-pr-and-fix-ci:** merge the base when the PR is behind ([#143](https://github.com/BehindTheMusicTree/agent-config-public/issues/143)) ([6aba2c6](https://github.com/BehindTheMusicTree/agent-config-public/commit/6aba2c6a4a823e7c7246bb425340458f428bc7b5))

## [3.13.1](https://github.com/BehindTheMusicTree/agent-config-public/compare/v3.13.0...v3.13.1) (2026-12-01)


### Bug Fixes

* use the agent-config-public repository name ([#140](https://github.com/BehindTheMusicTree/agent-config-public/issues/140)) ([18f2a50](https://github.com/BehindTheMusicTree/agent-config-public/commit/18f2a508bd18f9e3bf59e7f93418915596a7d72f))

## [3.13.0](https://github.com/BehindTheMusicTree/agent-config-public/compare/v3.12.0...v3.13.0) (2026-12-01)


### Features

* **clean-repos:** apply safe deletions without confirmation ([#138](https://github.com/BehindTheMusicTree/agent-config-public/issues/138)) ([b96cf53](https://github.com/BehindTheMusicTree/agent-config-public/commit/b96cf53b898da600947310f1f958a27c6ab6fb31))

## [3.12.0](https://github.com/BehindTheMusicTree/agent-config-public/compare/v3.11.2...v3.12.0) (2026-11-30)


### Features

* **handoff:** point resumed sessions at line ranges, not whole files ([#136](https://github.com/BehindTheMusicTree/agent-config-public/issues/136)) ([326e37e](https://github.com/BehindTheMusicTree/agent-config-public/commit/326e37e485535535b083cc89ae4d57c62e718a38))

## [3.11.2](https://github.com/BehindTheMusicTree/agent-config-public/compare/v3.11.1...v3.11.2) (2026-11-27)


### Bug Fixes

* **handoff:** honor the target client and model named in the arguments ([#132](https://github.com/BehindTheMusicTree/agent-config-public/issues/132)) ([e88f849](https://github.com/BehindTheMusicTree/agent-config-public/commit/e88f849c74490f81241a23895e65aac23c3c3a99))

## [3.11.1](https://github.com/BehindTheMusicTree/agent-config-public/compare/v3.11.0...v3.11.1) (2026-11-27)


### Bug Fixes

* **release:** skip Release Please repositories ([#130](https://github.com/BehindTheMusicTree/agent-config-public/issues/130)) ([11d5863](https://github.com/BehindTheMusicTree/agent-config-public/commit/11d58638cd15805afca32ae154942c2d541cfa34))

## [3.11.0](https://github.com/BehindTheMusicTree/agent-config-public/compare/v3.10.1...v3.11.0) (2026-11-26)


### Features

* **cleanup-session:** remove the caller worktree by default ([#125](https://github.com/BehindTheMusicTree/agent-config-public/issues/125)) ([7230a17](https://github.com/BehindTheMusicTree/agent-config-public/commit/7230a178d85fc840a7a6f6f957239c5a58bbe2a8))

## [3.10.1](https://github.com/BehindTheMusicTree/agent-config-public/compare/v3.10.0...v3.10.1) (2026-11-25)


### Bug Fixes

* **clean-repos:** ignore upstream tags in submodule unpushed check ([#123](https://github.com/BehindTheMusicTree/agent-config-public/issues/123)) ([0b022dd](https://github.com/BehindTheMusicTree/agent-config-public/commit/0b022ddda4445c86b869e5a652c60ffe291eca94))

## [3.10.0] - 2026-11-24

### Added

- `create-pr-and-fix-ci` now reports GitHub code-scanning alerts (blocking and non-blocking) from `ci-failure-context.py`, and forbids dismissing or suppressing them without approval.

## [3.9.0] - 2026-11-24

### Changed

- Select and verify the GitHub auto-merge method from the PR route for BehindTheMusicTree repositories, including resumed release, hotfix and back-merge PRs.

### Fixed

- Protect local files hidden by Git settings and recoverable unpublished submodule commits when cleaning worktrees.
- Cleanup removes worktrees with initialized submodules, using a single `--force` only after proving each submodule has no local changes, stash or unpushed commit; the scan announces it. A worktree that cannot be removed now reports git's message, and its branch is kept as `worktree-kept` instead of a false `not-fully-merged`. Branch deletion failures report `checked-out:<path>` or `delete-failed: <git message>`.

### CI

- Run organization conformance with the shared `github-workflows` v6.5.0 release.

## [3.8.1] - 2026-11-23

### Fixed

- Cleanup preserves the calling process and its ancestors during worktree removal. The caller’s active worktree is kept by default and can be removed with `--remove-caller-worktree`.
- Cleanup refreshes process observations during worker churn and reports `process-churn` when it cannot verify that a worktree is safe to clean.

### CI

- Check organization conformance on pushes and pull requests.

## [3.8.0] - 2026-11-23

### Added

- `pr-context.py` reports `release_please` (`none`, `manual` or `auto_merge`) from the base commit, and the PR policy gains a "Release-please repositories" section: the PR title sets the version, an auto-merged release is announced with its expected version, and a repository without release-please gets no release announcement.

### Fixed

- `clean-repos` no longer removes a merged worktree where a claude or codex session runs (detected by cwd, argv path or agent ancestor): the worktree, its branches and its processes are kept (`agent-session`). The session that runs the cleanup is ignored, so `cleanup-session` still removes its own worktree.

### Changed

- `create-pr` detects release-please from `pr-context.py` instead of looking for its files itself, and its report states the expected release (or none).
- The Python rule is shorter and limits the Django/DRF/PostgreSQL stack preference to new backend projects (mypy's Django plugin to Django projects), so it no longer reads as a default in other Python repositories.

### CI

- Declare the canonical workflow-level `concurrency` in `lint.yml` (cancels superseded PR runs) and `release-tag.yml` (one run per commit, never cancelled, so no release bump goes untagged) (refs BehindTheMusicTree/github-config#69).

## [3.7.2] - 2026-11-21

### Fixed

- `create-pr` and `create-pr-and-fix-ci` now fix every confirmed `introduced` review finding, `minor` ones included, before pushing; a finding is left unfixed only when it needs a design decision or exceeds the authorized scope, with the reason in the PR body. For actionable `pre-existing` findings they propose a tracking issue, created only with approval.

### Changed

- `create-pr` no longer asks whether CI enforces tests (organization settings own that), skips the changelog step in repositories managed by release-please, and reads the branch prefix check, PR template and merge method from `pr-context.py` (`--github` also queries the organization template and the allowed merge methods; an ambiguous merge method fails instead of being guessed).
- Plans handed to implementation must be implementation-ready (signatures, data shapes, API calls, files to change, tests to extend, saved contract excerpts); the handoff only classifies **Following** as `implement` when its plan is, otherwise the phase is `plan`, and **Pointers** reference local plan files and saved excerpts instead of sources to fetch again.

## [3.7.1] - 2026-11-19

### Fixed

- `new-worktree` and `new-worktree-and-serve` no longer document the removed `--plan` option, which made the setup script fail with `invalid-client`; the script now reports unknown options as `unknown-option:<opt>`.
- The README handoff examples show `<model flags>` in the Claude and Codex restart commands.

## [3.7.0] - 2026-11-19

### Added

- Handoff: a **Following** section holds the one task the next session handles; its phase (`plan`, `diag`, `implement`, `pr-bump-release`) selects the model and effort of the restart command from the handoff model table in the global instructions.

### Changed

- Handoff prints the restart command alone in a fenced block, on its own lines, so it copies in one selection.

## [3.6.2] - 2026-11-19

### Fixed

- In Claude, handoff compares the resume directory with the session's launch directory instead of the shell's current directory, so a session that `cd`-ed into another checkout prints `/exit` and `cd` rather than a `/clear` that would restart in the wrong project. The restart is a single command, `cd '<resume directory>' && claude '@<recap path>'`.
- In Codex, the handoff restart is also a single command: `codex -C '<resume directory>' '<instruction to read the recap>'` passes the read instruction as the first message.

## [3.6.1] - 2026-11-18

### Changed

- `new-worktree` and `new-worktree-and-serve` read a repository's setup instructions only when its root `CLAUDE.md` or `AGENTS.md` has a setup-like heading (setup, install, getting started, quick start, prerequisites, bootstrap): the script reports them as `setup_docs=` instead of always printing `check_claude_md_setup=true`, saving a file read in most repositories.

### Fixed

- Handoff recaps start with a resume check that stops a session started outside the resume directory.
- The graphify hook targets the repository of Read/Grep/Glob paths and seeds linked worktrees in the background.

## [3.6.0] - 2026-11-18

### Added

- `check-project-agents.py` verifies nested `AGENTS.md` / `CLAUDE.md` pairs and rejects client-specific instruction files (Copilot, Cursor, Windsurf, Cline, Gemini).
- Contributor `AGENTS.md` and `CLAUDE.md` for this repository.

## [3.5.0] - 2026-11-18

### Added

- Managed Claude permissions: `settings/permissions.json` fragments from each source are merged into `~/.claude/settings.json` during multi-source synchronization (`scripts/sync-claude-permissions.py` for a manual run).
- `clean-repos` / `cleanup-session`: `apply --remove-equivalent` removes clean, idle worktrees (branch or detached HEAD, no open PR) whose content is proven on trunk (`worktree-equivalent`, `reason=content-on-trunk`); without the flag they are kept (`equivalent-not-enabled`).
- `scripts/migrate-plans.sh [--apply] <root>` moves legacy `.agent-plans/` contents into the central plan directories (dry run by default, never overwrites).

### Changed

- Plans are centralized in `<git-common-dir>/agent-plans/<repo>-<branch>/` (same key as handoffs) instead of `.agent-plans/` in each worktree; `clean-repos` removes `agent-plans/<key>` together with its branch (`stale-handoff`).

### Removed

- `.agent-plans/` mechanics: `scripts/plan-ledger.py` and the `create-pr` plan reconciliation, `scripts/sync-plan-directory.py` and the `plansDirectory` setting, `new-worktree-setup.sh --plan`, the `agent-plans-present` / `archived-plans` clean-repos outputs, and `.agent-plans` from the global Git exclusion (`.agent-tmp/` is unchanged).

### Fixed

- `--exclude <sha>` protects a detached-HEAD worktree.
- `clean-repos` / `cleanup-session`: `--stale-empty-days 08` (or `09`) no longer fails as an invalid octal number; the value is read as base 10.

## [3.4.0] - 2026-11-18

### Changed

- Plan lifecycle: `create-pr` reconciles `.agent-plans/` into the PR body and follow-up issues and records it in a ledger (`scripts/plan-ledger.py record|status`); `cleanup-session` treats reconciled plans as disposable and asks only about unreconciled or modified ones.
- `new-worktree-setup.sh --plan <abs path>` moves the session's plan-mode file into the new worktree's `.agent-plans/`, verified with `cmp`.
- `clean-repos` / `cleanup-session` remove `agent-handoff-*.md` recaps from the common git dir once their branch is gone or deleted by the same `apply` (`stale-handoff`, `deleted-handoffs=`); trunk and detached-HEAD recaps expire after `--handoff-days` (default 7). `--keep-handoffs` disables it; `--exclude` with a branch or the recap's absolute path protects one.

### Fixed

- `clean-repos` / `cleanup-session`: `--exclude` accepts an absolute worktree path, which protects that worktree and its branch and is the only way to exclude a detached HEAD; `apply` no longer spends time on the scan-only `likely-superseded-by` hint for unmerged worktrees.

## [3.3.0] - 2026-11-17

### Changed

- `clean-repos` now inventories every worktree: a new `unmerged-worktree` category reports unmerged commits, open PRs and detached HEADs (with `likely-superseded-by=#N` hints) and `apply` never removes them.

## [3.2.1] - 2026-11-17

### Changed

- `clean-repos` stale-empty threshold default lowered from 7 to 1 day (`--stale-empty-days`).

## [3.2.0] - 2026-11-17

### Changed

- Store plans in ignored `.agent-plans/` directories and protect them from worktree cleanup until the user decides their fate; manage both agent directory exclusions.
- `clean-repos` removes never-committed worktrees and their branches once the branch is older than `--stale-empty-days` (default 7, lowered to 1 in a later release) and the worktree is clean and idle (no process mentions it, `lsof` shows nothing open); recent, dirty or in-use ones stay untouched.

## [3.1.3] - 2026-11-15

### Changed

- Instruction installation and release synchronization manage the global Git exclusion for `.agent-tmp/`, removing per-task ignore setup while preserving personal rules.
- Keep task scratch files in ignored worktree storage; session cleanup accounts for external artifacts and removes its own temporary logs.

### Fixed

- Protect task scratch files when a repository overrides the global Git excludes file.

## [3.1.2] - 2026-11-14

### Fixed

- Handoffs preserve task authorization without spreading recap-only restrictions; release workflows confirm a concrete proposal before mutations and retain approval across handoffs.

## [3.1.1] - 2026-11-13

### Fixed

- Worktree setup respects pinned Python versions and reports failed dev dependency installs.

## [3.1.0] - 2026-11-13

### Changed

- `create-pr` now carries the changelog conventions (category order, no "Test" category, entries under `[Unreleased]`) and says not to put contributor guidelines or example entries in the changelog itself, since examples duplicating the `[Unreleased]` heading misled agents.
- `cleanup-session` no longer asks before the machine-wide docker prunes or `docker-unstick`; apply runs them, and only other branches, worktrees and compose projects still need confirmation

### Fixed

- The graphify freshness tests wait for the hook's detached refresh before deleting their temporary directory, so CI no longer fails intermittently with "Directory not empty"
- The instruction adapter test ignores the checkout path when checking that the Codex output has no `/graphify` reference, so a checkout whose path contains "graphify" no longer fails it

## [3.0.2] - 2026-11-12

### Fixed

- The Claude adapter tells Claude to query an existing graphify graph (`graphify query --budget`, `explain`, `path`) for structure questions before broad `rg` or whole-file reads, as the Codex adapter already does; the once-per-session hook notice alone was lost in long sessions, which then read whole files to answer them

## [3.0.1] - 2026-11-12

### Fixed

- `review` and `create-pr` state inline that the user's invocation is their explicit request for the fresh reviewer subagent, and `review` names the Agent call to make, so Claude no longer declines the reviewer as an unrequested subagent; a standalone `review` now carries the same authorization

## [3.0.0] - 2026-11-11

### Changed

- `handoff` writes the recap with a Bash heredoc, so overwriting a previous recap no longer fails and forces a read of the old file, and its **Pointers** list only what the first remaining step needs
- `handoff` assumes the recap is resumed right away: it collects repository state in one read-only git call shared with the save step, no longer verifies each claim (including PR status) separately, and no longer tells the next session to re-verify state, saving tool round trips in the long session that writes it
- `handoff` targets a resume directory, the checkout of the feature in progress or of the next feature's repository: the recap is saved there as `agent-handoff-<repo>-<branch>.md`, and when that directory is not the current one the closing line says to start the new session there (`/exit`, then `cd <dir> && claude`; `codex -C <dir>`) so it loads that project's instructions
- The PR policy states that invoking `create-pr` authorizes its single independent reviewer (and `create-pr-and-fix-ci` its delta re-reviews), that a reviewer never delegates further, and that an unavailable independent reviewer stops the workflow when the project requires one; it allows `gh pr merge --admin` only when a required review on a solo-maintained repository is the last blocker, after every check has passed
- `create-pr-and-fix-ci` enables auto-merge right away when resuming an existing PR without it; `cleanup-session` runs only once the session's PR is merged; `release` places a release requested in a multi-PR plan once, at the end

### Removed

- **Breaking:** workflow policies. Workflows no longer read `<agent home>/agent-config/workflow-policies/<workflow>.md`, saving a tool call at each start; their rules now live in the workflows and the PR policy. An instruction source containing `instructions/workflows/` makes `install-instructions.py` and `validate.py` fail, and reinstalling or restoring removes the policies a previous version installed

### CI

- Pin the shared release workflows to the lag-tolerant github-workflows commit 79c1362, so tag creation tolerates GitHub read-after-write delays.

## [2.6.1] - 2026-11-11

### Changed

- The Claude graphify freshness hook tells each session once how to use the graph (`graphify query --budget`, `explain path::symbol`, `path` for structure; `rg`/`Read` for function bodies and call sites) instead of delegating to `graphify hook-guard` on every search, which repeated a `MANDATORY` nudge on each call, and it no longer tells the agent to use `rg`/`Read` on every edit-triggered refresh

### Fixed

- `scripts/validate.py` ignores gitignored top-level directories such as `graphify-out/`, so `scripts/lint.sh` passes in a local checkout the graphify hook has populated

## [2.6.0] - 2026-11-10

### Added

- Codex graphify freshness: release synchronization registers `scripts/graphify-fresh.sh --client codex` as a managed `PreToolUse` hook in `~/.codex/hooks.json` (`scripts/sync-codex-hooks.py`), preserving other hooks and rolling back with the rest of the synchronization; `--client codex` refreshes the graph in silence, without injected context or `graphify hook-guard`
- The Codex adapter points the agent to the installed graphify skill for codebase questions when a graph exists
- `create-pr-and-fix-ci` reviews each CI fix on its own delta (`<last reviewed SHA>..HEAD`) before pushing it, with mechanical exemptions reported, and its output lists the re-reviews
- Review findings carry a provenance: `pre-existing` bugs are reported separately and do not block the PR
- Bug-fix PRs are checked for root cause and other occurrences of the same bug class
- A confirmed finding that exposes a missing or outdated convention, or recurs, now proposes a durable fix (instruction line, rule, lint or check)

### Changed

- This repository now ignores `graphify-out/`, so the graphify freshness hook keeps its graph up to date here
- `create-pr` looks for the PR template locally, then in the organization's `.github` repo (which `--body-file` otherwise bypasses), then falls back to a built-in template with Summary, Changes, Test plan, Screenshots, Risk, How to revert and Deployment notes

## [2.5.1] - 2026-11-10

### Fixed

- Installing a release that adds plugin content (such as `hooks/`) no longer ships an incomplete plugin when the launching checkout is older than the release: `--sync-local` and `--check` now run the installer from the verified release snapshot instead of the checkout
- A stale marketplace stage or Claude plugin cache is rebuilt (and reinstalled) instead of aborting with "differs from release"; the check still fails if the result differs

### Changed

- The graphify freshness hook now activates on a versioned `.gitignore` entry for `graphify-out/` instead of an existing main-checkout graph, and builds the first graph in the background (with a one-time notice) when none exists
- The packaged plugin directories are defined once (`PLUGIN_DIRS`) and `validate.py` fails on an unpackaged top-level directory or a hook path outside them

## [2.5.0] - 2026-11-10

### Added

- Claude plugin `PreToolUse` hook (`hooks/hooks.json`, `scripts/graphify-fresh.sh`) that keeps graphify graphs fresh at read time: it seeds linked worktrees from the main checkout, refreshes stale graphs in the background and delegates the nudge to `graphify hook-guard` only when the graph matches the checkout

### Changed

- `create-pr` now requires filling test gaps at the right level and documentation gaps in the PR itself, instead of leaving them as stated limitations

## [2.4.3] - 2026-11-09

### Fixed

- `clean-repos` no longer kills processes of a different worktree whose path merely starts with the cleaned one (`feature-a` vs `feature-ab`); process matching is now literal and boundary-anchored
- `clean-repos` skips remote deletion for a repo when `gh` cannot list open PRs, instead of treating the failure as "no open PRs"
- `clean-repos` skill text now matches the script: verified/unverified squash-merged branches, `-D` after an ancestry or content check, `worktrees-new-empty`, and every skip reason

### Changed

- `clean-repos scan` reports each dirty worktree with its tracked and untracked counts, listing untracked files and flagging deletions-only changes

## [2.4.2] - 2026-11-07

### Changed

- Run the Claude `release` and `update-skill` workflows on the session model instead of forcing Opus or Sonnet, avoiding a model switch that discards the prompt cache.

## [2.4.1] - 2026-11-06

### Fixed

- Choose the correct worktree base when stale release or hotfix branches exist.

## [2.4.0] - 2026-11-06

### Changed

- Prepare version changes through PRs and delegate release tags to CI; publish version changelog notes with explicit retry checks.

### Fixed

- Install dependencies with `uv sync` in new worktrees of uv projects, and detect text `bun.lock` files.
- Detect Gitflow only from concrete branch evidence, not from documentation mentioning it; worktree scripts share the same detection.
- Preserve complete release notes when Markdown examples contain version headings.

## [2.3.0] - 2026-11-04

- Add session handoffs saved outside the working tree for resuming work in a fresh session.
