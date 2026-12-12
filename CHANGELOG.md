# Changelog

## [0.3.0-rc.3](https://github.com/benchhand/benchhand-next/compare/rc/v0.3.0-rc.2...rc/v0.3.0-rc.3) (2026-12-10)


### Features

* **chain:** order findings through spec 008's builder, and refresh on cli only ([#303](https://github.com/benchhand/benchhand-next/issues/303)) ([02532f9](https://github.com/benchhand/benchhand-next/commit/02532f9b5fc8b7009c37523235780011416c2baf))
* **contracts:** common/finding 1.3.0 allows line and column beside host_path ([#276](https://github.com/benchhand/benchhand-next/issues/276)) ([64febe5](https://github.com/benchhand/benchhand-next/commit/64febe568f81145c7a27529840fc4ac34c7d7fc6))
* **contracts:** flow/gate-state 0.1.0 with GateState ([#266](https://github.com/benchhand/benchhand-next/issues/266)) ([0345cc4](https://github.com/benchhand/benchhand-next/commit/0345cc4208221a536fe7ce30bef6b881eca1dbd8))
* **contracts:** flow/guide 0.1.0 with GuideRequest and GuideTool ([#265](https://github.com/benchhand/benchhand-next/issues/265)) ([68e18d3](https://github.com/benchhand/benchhand-next/commit/68e18d3ea742676d4ba89b0a35398cca7c02fbcf))
* **contracts:** flow/guide GuidePayload, with a project and a no-project variant ([#267](https://github.com/benchhand/benchhand-next/issues/267)) ([21cec81](https://github.com/benchhand/benchhand-next/commit/21cec81c8976b8e933d76c3eda95c2bac8c461a6))
* **contracts:** jobs/tools 0.1.0 with the four jobs.* tool descriptors ([#261](https://github.com/benchhand/benchhand-next/issues/261)) ([9e7f47c](https://github.com/benchhand/benchhand-next/commit/9e7f47ccb398ab423756427c0108f6e78fa8f93e))
* **contracts:** the admin refusal names the provider admin command, carried by ToolDescriptor.cli_command ([#273](https://github.com/benchhand/benchhand-next/issues/273)) ([1e9182f](https://github.com/benchhand/benchhand-next/commit/1e9182fe08e235e0852b13ec1f41ced74dd4e9da))
* **contracts:** the drift gate fails a contract change without the right version bump ([#262](https://github.com/benchhand/benchhand-next/issues/262)) ([660d41f](https://github.com/benchhand/benchhand-next/commit/660d41f82798e1ed3441d0f7e87183fbb31d3b2d))
* **envelope:** a measurement finding carries its measured value and limit ([#278](https://github.com/benchhand/benchhand-next/issues/278)) ([0954e6b](https://github.com/benchhand/benchhand-next/commit/0954e6b0f4762d4088c5bf5a91c0019800e29d8d))
* **envelope:** a measurement finding fills the measured and limit quantities ([0954e6b](https://github.com/benchhand/benchhand-next/commit/0954e6b0f4762d4088c5bf5a91c0019800e29d8d))
* **envelope:** a measurement finding names its part, value with unit and limit ([#275](https://github.com/benchhand/benchhand-next/issues/275)) ([af5b129](https://github.com/benchhand/benchhand-next/commit/af5b129fd4efe2405d10b39a51d0d705c516edbe))
* **envelope:** read errors name their line; part findings name the parts, file and line ([#280](https://github.com/benchhand/benchhand-next/issues/280)) ([8dc68f4](https://github.com/benchhand/benchhand-next/commit/8dc68f4b946ca74c26494438a903fab62ef87fe7))
* **envelope:** the result envelope builder in core (008 bhn-9l9) ([#183](https://github.com/benchhand/benchhand-next/issues/183)) ([6fd59e5](https://github.com/benchhand/benchhand-next/commit/6fd59e5d2563981a2e271470ea1b5c304a258564))
* **flow:** legacy flow-state settler, not wired in yet (security cut S12) ([#257](https://github.com/benchhand/benchhand-next/issues/257)) ([156a19d](https://github.com/benchhand/benchhand-next/commit/156a19d40ba118bdf9f24bcebae7957c4fc18522))
* **guide:** a unit narrows the guide to its record item ([#282](https://github.com/benchhand/benchhand-next/issues/282)) ([81cc5a7](https://github.com/benchhand/benchhand-next/commit/81cc5a7984509c5dcc9ae24a12d490923171a1d8))
* **guide:** a unit narrows the guide to its record item's gates, findings and next actions ([81cc5a7](https://github.com/benchhand/benchhand-next/commit/81cc5a7984509c5dcc9ae24a12d490923171a1d8))
* **guide:** the analysis, critique, reconcile, design-freeze and release guides ([#272](https://github.com/benchhand/benchhand-next/issues/272)) ([357fb34](https://github.com/benchhand/benchhand-next/commit/357fb345e2166e0715a8216e95d1306bfa488c72))
* **guide:** the guide service returns a stage's steps, tools, gates and next actions ([#281](https://github.com/benchhand/benchhand-next/issues/281)) ([d73e3f6](https://github.com/benchhand/benchhand-next/commit/d73e3f6cd318a3c7664984749eb4c47255dea248))
* **guide:** the layout, parts, detail and bom guides ([#277](https://github.com/benchhand/benchhand-next/issues/277)) ([065d92c](https://github.com/benchhand/benchhand-next/commit/065d92c291dbcf7525e818eaf94fd78de68f225c))
* **guide:** the tools notes and the open-project guide ([#268](https://github.com/benchhand/benchhand-next/issues/268)) ([a7b1338](https://github.com/benchhand/benchhand-next/commit/a7b133889cbdaf84442cbe5165324f7035bdfeba))
* **jobs:** a pipes mode for SupervisedProcess ([#295](https://github.com/benchhand/benchhand-next/issues/295)) ([39e1ec4](https://github.com/benchhand/benchhand-next/commit/39e1ec4830edafaa1d3f64474d42c188c29e2d41))
* **jobs:** checkpoints over a stand-in store ([#286](https://github.com/benchhand/benchhand-next/issues/286)) ([4731ab6](https://github.com/benchhand/benchhand-next/commit/4731ab626d5d17f6354beeb8d1140941bf1cf90d))
* **jobs:** commit and confirm a start before the spawn; journal fallback and pruning ([#287](https://github.com/benchhand/benchhand-next/issues/287)) ([e062529](https://github.com/benchhand/benchhand-next/commit/e0625294d10a73062b5345e521d2e3f314c6c9bf))
* **jobs:** fail a job whose output is over the result cap; prune after each final write (spec 004 S5) ([#308](https://github.com/benchhand/benchhand-next/issues/308)) ([452ac0d](https://github.com/benchhand/benchhand-next/commit/452ac0d09c78378b7edc2a8e3ae127cfba045c7e))
* **jobs:** finalise a job at reap and keep its result with a digest ([#293](https://github.com/benchhand/benchhand-next/issues/293)) ([4572832](https://github.com/benchhand/benchhand-next/commit/45728321b5cdbca756359058d859a274f0b557a0))
* **jobs:** idempotency keys: key conflicts, the journal-off refusal and claim-holder judging ([#299](https://github.com/benchhand/benchhand-next/issues/299)) ([ae23933](https://github.com/benchhand/benchhand-next/commit/ae23933662ef8d1f231794c36b3c83fc752bbdbc))
* **jobs:** job_result serves the kept result by its fixed path (spec 004 B5) ([#307](https://github.com/benchhand/benchhand-next/issues/307)) ([6b2c567](https://github.com/benchhand/benchhand-next/commit/6b2c5671acf292cd2f4ae151648835fbf3b67d90))
* **jobs:** JobKinds registry and the own-tool kind refusal ([#297](https://github.com/benchhand/benchhand-next/issues/297)) ([5bd3536](https://github.com/benchhand/benchhand-next/commit/5bd3536aecff9b479031e40799e0d3caed6fdcd5))
* **jobs:** judge interrupted jobs at start and when asked; offer the re-run call ([#294](https://github.com/benchhand/benchhand-next/issues/294)) ([9ebab1d](https://github.com/benchhand/benchhand-next/commit/9ebab1db1a45af282bb24a044e95bf3721a7b2c2))
* **jobs:** refuse a start past max_running_jobs with jobs.too_many_running (spec 004 S5) ([#306](https://github.com/benchhand/benchhand-next/issues/306)) ([7e94ccd](https://github.com/benchhand/benchhand-next/commit/7e94ccd2fa92f9f63ca71f3cbedadb48706b462b))
* **jobs:** report the state database's reset findings in StartReport ([#300](https://github.com/benchhand/benchhand-next/issues/300)) ([74d320d](https://github.com/benchhand/benchhand-next/commit/74d320d31c2e047909fbb5adc923ed09147b486d))
* **jobs:** staging_state() and removal of stale staging folders at the service start ([#298](https://github.com/benchhand/benchhand-next/issues/298)) ([6df0ccd](https://github.com/benchhand/benchhand-next/commit/6df0ccd3ebb46909462e93f32da7745fd6186f7a))
* **jobs:** start_job, job_status and cancel_job as typed outcomes (spec 004 B5) ([#304](https://github.com/benchhand/benchhand-next/issues/304)) ([e4d04af](https://github.com/benchhand/benchhand-next/commit/e4d04afc74a968f536bd2e863adde571847103f6))
* **jobs:** the job journal opens through spec 003's state database ([#290](https://github.com/benchhand/benchhand-next/issues/290)) ([cb1cd62](https://github.com/benchhand/benchhand-next/commit/cb1cd62699db1a7bd4e4bc24498257ce685c8218))
* **jobs:** the job service keeps its records in the state database journal ([#279](https://github.com/benchhand/benchhand-next/issues/279)) ([41be281](https://github.com/benchhand/benchhand-next/commit/41be281bbf7cc65840f900d94fef2e95110d86dc))
* **jobs:** the ResultFinaliser protocol and the FinishedJob record ([#285](https://github.com/benchhand/benchhand-next/issues/285)) ([507c82c](https://github.com/benchhand/benchhand-next/commit/507c82c317e758c5455dce9aec45c0c6aae7639a))
* **jobs:** the service runs work through the JobWork protocol ([#289](https://github.com/benchhand/benchhand-next/issues/289)) ([2483495](https://github.com/benchhand/benchhand-next/commit/24834951672a447f53e19e8d46314c1e22e8a8eb))
* **middleware:** the chain re-derives order and guidance from the final findings ([#283](https://github.com/benchhand/benchhand-next/issues/283)) ([3495300](https://github.com/benchhand/benchhand-next/commit/34953009cd943a956776950b21f762232605b610))
* **middleware:** the chain's ResultFinaliser for finished jobs ([#288](https://github.com/benchhand/benchhand-next/issues/288)) ([9d400ee](https://github.com/benchhand/benchhand-next/commit/9d400eeb569c66443c1909642e4de51e59a9abf7))


### Bug Fixes

* 008 and 011 low review findings (order copy, publish errors and lock, redaction test) ([#296](https://github.com/benchhand/benchhand-next/issues/296)) ([7b1416a](https://github.com/benchhand/benchhand-next/commit/7b1416a85b1dedb8c05a48c55219f3e89bc4b343))
* **contracts:** a cyclic Python value is refused with the i-json rule instead of RecursionError ([#271](https://github.com/benchhand/benchhand-next/issues/271)) ([5c9346a](https://github.com/benchhand/benchhand-next/commit/5c9346a80d7fce23300596b169043d834502ed70))
* **contracts:** report removing an evaluating keyword under unevaluated* as breaking ([#259](https://github.com/benchhand/benchhand-next/issues/259)) ([d9e5158](https://github.com/benchhand/benchhand-next/commit/d9e51580b975a405146a0fa70ce2672d2f5d16e9))
* **deps:** update npm non-major ([dc0774c](https://github.com/benchhand/benchhand-next/commit/dc0774c06135a850889c292437044374f67f5e0c))
* **evidence:** a source name that isn't strict UTF-8 refuses instead of crashing assess() ([#269](https://github.com/benchhand/benchhand-next/issues/269)) ([e17b6fc](https://github.com/benchhand/benchhand-next/commit/e17b6fc45b99cd1f88fe16cef69cefe0e5fe4123))
* **jobs:** a job log is capped at its bound with one truncation line; result files stay raw user data ([#274](https://github.com/benchhand/benchhand-next/issues/274)) ([c932416](https://github.com/benchhand/benchhand-next/commit/c9324168828bd7d638a452423712565ad4767a3b))
* **release:** send the tag name with the draft notes edit, so the draft keeps its tag ([#247](https://github.com/benchhand/benchhand-next/issues/247)) ([811018c](https://github.com/benchhand/benchhand-next/commit/811018c906420ef1d1147e4ad0560016722643bc))


### Refactors

* **audit:** plain daily audit with rotation and retention (security cut S15) ([#251](https://github.com/benchhand/benchhand-next/issues/251)) ([440223f](https://github.com/benchhand/benchhand-next/commit/440223f76f558fa0f043d003af54eb8cbac99e7c))
* **cel:** CEL limits become fixed constants; cel/settings 0.3.0 (security cut S25) ([#253](https://github.com/benchhand/benchhand-next/issues/253)) ([2606c51](https://github.com/benchhand/benchhand-next/commit/2606c512ec9cb7470c96c1de5e257b7c683919f5))
* **env:** doctor and setup limits become fixed constants; config/benchhand 0.12.0 (security cut S24) ([#255](https://github.com/benchhand/benchhand-next/issues/255)) ([72e4c3e](https://github.com/benchhand/benchhand-next/commit/72e4c3e55a03609fe8fd99600538d96b8bdb7f2c))
* **env:** setup plan digest over the resolved root path (security cut S21) ([#249](https://github.com/benchhand/benchhand-next/issues/249)) ([57a003f](https://github.com/benchhand/benchhand-next/commit/57a003ff869cd15451eb992ecc3ca4345e1fdf61))
* **findings:** findings quote capped scalars only; record.url_credentials removed (security cut S19) ([#256](https://github.com/benchhand/benchhand-next/issues/256)) ([7f247bd](https://github.com/benchhand/benchhand-next/commit/7f247bd38a37fba6c58a6ff54ac6135827ee6e0a))
* **flow:** flow limits become fixed constants; config/benchhand 0.13.0 (security cut S23) ([#270](https://github.com/benchhand/benchhand-next/issues/270)) ([2973163](https://github.com/benchhand/benchhand-next/commit/2973163aca33bad72e78f074f2fce3a0607e97f7))
* **flow:** the flow write is one record transaction, with the legacy settler wired in (security cut S13) ([#263](https://github.com/benchhand/benchhand-next/issues/263)) ([a7c0061](https://github.com/benchhand/benchhand-next/commit/a7c0061b5190246650ab3904315ba8ce914d6e20))
* **jobs:** each start carries its call's finaliser; KeepOutput removed (spec 004 B5) ([#309](https://github.com/benchhand/benchhand-next/issues/309)) ([44335ce](https://github.com/benchhand/benchhand-next/commit/44335ce882ea20f37395833713eb074239d62827))
* **provider:** remove provider trust; a pinned manifest loads as its path (security cut S20) ([#252](https://github.com/benchhand/benchhand-next/issues/252)) ([b7d9d5f](https://github.com/benchhand/benchhand-next/commit/b7d9d5f618dac0f76fe71a21ad33c0ca89de5b6d))
* **record:** assembly occurrence, subassembly, step and retained-id limits retired (security cut S22) ([#248](https://github.com/benchhand/benchhand-next/issues/248)) ([32e1496](https://github.com/benchhand/benchhand-next/commit/32e149640e45173800cca6ef5111aacead8521da))
* **record:** evidence read once, anchor on frozen records only, bounded git observation (security cut S16) ([#243](https://github.com/benchhand/benchhand-next/issues/243)) ([d8c08b7](https://github.com/benchhand/benchhand-next/commit/d8c08b7744b4a43bd8afc3e1117a8789a125f98a))
* **record:** journal /2 with after-states, rename commit point, conflict-safe recovery (security cut S11) ([#250](https://github.com/benchhand/benchhand-next/issues/250)) ([7a7ce69](https://github.com/benchhand/benchhand-next/commit/7a7ce69419750828b4580fb37669e214cf5143bd))
* **storage:** main line read through git, git optional, max_git_file_bytes retired (security cut S8) ([#245](https://github.com/benchhand/benchhand-next/issues/245)) ([a40e55d](https://github.com/benchhand/benchhand-next/commit/a40e55da6e60ef1789bbc18a3c9ba3a66a05e6dd))

## [0.3.0-rc.2](https://github.com/benchhand/benchhand-next/compare/rc/v0.3.0-rc.1...rc/v0.3.0-rc.2) (2026-12-07)


### Features

* **config:** providers.select narrows a project's providers by manifest name (009/010 bhn-fw0s) ([272a0ec](https://github.com/benchhand/benchhand-next/commit/272a0ec71a555d51f998acb37073523e750d84dd))
* **contracts:** provider/cli 0.1.0, the provider CLI mount's inputs and two descriptors (010 bhn-falo) ([c51e6b3](https://github.com/benchhand/benchhand-next/commit/c51e6b3cca7c3389add0838b599ae2bc53287f56))
* **storage:** kept and disposable state tables; reset only on confirmed corruption (security cut S7) ([#237](https://github.com/benchhand/benchhand-next/issues/237)) ([a131f8d](https://github.com/benchhand/benchhand-next/commit/a131f8d37917eb6c3dc62d2cc3f6540677bb2523))


### Bug Fixes

* **config:** one shared limit gate refuses unusable limit values (005 bhn-i5fi) ([#210](https://github.com/benchhand/benchhand-next/issues/210)) ([551db1c](https://github.com/benchhand/benchhand-next/commit/551db1c6d6e49bb3196d5d78f4810dc7f34f0f19))


### Refactors

* **config:** plain precedence, retired keys and fixed job caps (security cut S4) ([#228](https://github.com/benchhand/benchhand-next/issues/228)) ([1b1b33a](https://github.com/benchhand/benchhand-next/commit/1b1b33a24baf1e9a1fabdbd0d7aac80e0f5fa3de))
* **guide,config:** plain packaged reads, realpath provider dedupe (security cut S17) ([#240](https://github.com/benchhand/benchhand-next/issues/240)) ([67f4c30](https://github.com/benchhand/benchhand-next/commit/67f4c3009aa8a87aab8df98ba9cfec9ddb5f7128))
* **middleware:** plain root containment, no file identity, schema test in contracts (security cut S14) ([#241](https://github.com/benchhand/benchhand-next/issues/241)) ([a5a607a](https://github.com/benchhand/benchhand-next/commit/a5a607a222ab0c8bd0402bdee9fc9605535912aa))
* **record:** fixed read caps and one bounded YAML loader (security cut S9) ([#233](https://github.com/benchhand/benchhand-next/issues/233)) ([a382944](https://github.com/benchhand/benchhand-next/commit/a3829443abde7b55402c4b78a26f5a89480a04d2))
* **record:** writes through inside/read_regular/write_atomic, no folder identity (security cut S10) ([#242](https://github.com/benchhand/benchhand-next/issues/242)) ([c0fa73d](https://github.com/benchhand/benchhand-next/commit/c0fa73da3574e9abc96a17ade536097237b41174))
* **storage:** one project lock, atomic writes and lock-free coherent reads (security cut S5) ([#226](https://github.com/benchhand/benchhand-next/issues/226)) ([db51e62](https://github.com/benchhand/benchhand-next/commit/db51e62ce08822c8437b369189de37d179a3d1e2))
* **storage:** open the state DB by path, drop link, mode, owner and identity checks (security cut S6) ([#232](https://github.com/benchhand/benchhand-next/issues/232)) ([261f384](https://github.com/benchhand/benchhand-next/commit/261f384b76ac4f5ffc94ce046dfd9d96855415b6))

## Changelog
