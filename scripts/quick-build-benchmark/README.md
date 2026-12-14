# Temporary fork benchmark

These files are staged for the temporary `GH-0000-quick-build-measurement` branch of `HASMAC-AS/rdf4j`. They do not change the production build. The workflow's parent is the fixed candidate; its helpers are copied outside the checkout before switching among three immutable source commits.

| Variant | Commit | Change from baseline |
| --- | --- | --- |
| baseline | `7d99941763c310a835844b7217dfab7a82296d3b` | Original upstream main |
| packaging | `0ceb0107eb92e67fb0ff46eb05f6f3cebfe5adaa` | Packaging changes, default JVM collector |
| candidate | `08da7be21ed628e090ca690dc4025e87d0782584` | Packaging changes plus Parallel GC and documentation |

The job uses one standard public Ubuntu 24.04 runner, Temurin `25.0.5+8`, Apache Maven `3.9.16` verified against its official SHA-512, and Node 22 (Workbench requires at least 22.12.0). Every build uses a 2 GiB maximum heap, four active processors, the same checkout path, and the same Maven/npm cache. There is no parallel Maven reactor, cross-job cache, or competing benchmark process.

Baseline and candidate receive untimed warm builds first. Each starts offline; only an explicit missing offline dependency permits an online retry. The two small focused test selections also warm their providers before measurements. The measured sequence is **candidate A, packaging A, baseline A, baseline B, packaging B, candidate B**. Each is an offline `mvn clean install -Pquick`; npm also runs offline from its warm cache. Test compilation, annotation processing, frontend compilation, and installed artifacts stay enabled. Every invocation has its own Python process for elapsed time, child CPU time, and Linux maximum waited-child RSS. That RSS is not the simultaneous memory use of the entire process tree.

Immediately after each successful timed install, the job inventories every compiled test class, JMH metadata file, generated annotation source, and installed RDF4J archive/POM. Installation receipts tie every inventoried artifact to that run's owning-module clean and install records. All six inventories must match the baseline under the documented archive normalization, with only the four changed Maven coordinates allowed to have POM differences. Structural POM diffs remain in the evidence for review. Test outputs require exact hashes; no bytecode normalization is used.

After measurements, the candidate runs `JellyBundleIT` and `BenchmarkJarIT` with `-Pquick -DskipITs=false`, keeping unit tests skipped. This exercises the explicit benchmark-packaging override. `BenchmarkMetadataSmokeTest` runs separately with `-DskipTests=false`. Their eight test cases must pass with zero skipped tests. The executable server distribution is then extracted into an isolated temporary directory, its archive/launcher contract checked, and six server/Workbench routes exercised. The harness stops only its own server process.

The summary reports all individual runs, two-sample means and ranges, total CPU, process peak RSS, packaging's contribution, and the additional GC contribution. Two samples on one runner are descriptive evidence, not a strong statistical-confidence claim. A result is valid only if every source revision remained clean, all measured controls match, and all validation stages passed. No timings from earlier local exploratory or contended builds are used.

The workflow requests only `contents: read`, disables credential persistence, has a 90-minute limit, and uploads only explicitly selected logs, JSON, Markdown, and sanitized test reports for three days. Raw environment/settings files, executable artifacts, and JFR recordings are excluded. Existing fork push workflows may also run on their own runners. Standard public GitHub-hosted runner compute is free; artifact storage uses the repository owner's allowance. Fork Actions must be enabled before pushing the temporary branch.

Implementation validation before publication consists of Python/YAML syntax checks, synthetic per-run accounting/provenance checks, synthetic focused-report checks, and independent review. No local Maven build is run by these staging checks. The actual six builds and runtime acceptance checks execute only in the authorized fork workflow.

Primary references: [GitHub runner resources](https://docs.github.com/en/actions/reference/runners/github-hosted-runners), [workflow triggers](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows), [Actions billing](https://docs.github.com/en/billing/concepts/product-billing/github-actions), [Maven distribution](https://downloads.apache.org/maven/maven-3/3.9.16/binaries/), and [Failsafe skipITs](https://maven.apache.org/surefire/maven-failsafe-plugin/integration-test-mojo.html#skipITs).
