# REST API study replication

This package holds nine local Java suites, masked recordings and checks for paper commit ad952c0. The [result map](MANIFEST.md) shows the inputs, outputs and limits. In paper commit 628b529, Table III on tests that run alone, Table V on suite sizes and the three EvoMaster rows of Figure 2 remain outside this map.

## Saved results

Start at the repository root in a full Git clone. Install Python 3.10, Python 3.12 and uv. When working offline, use local wheels for the installation steps with `--no-index --find-links /path/to/wheels`. Run the seal before generating outputs. It lists the supplied files and omits itself.

```bash
cd replication
python3.10 -m venv --without-pip .venv/tables
uv pip install --python .venv/tables/bin/python -r requirements.txt
source .venv/tables/bin/activate
sha256sum -c provenance/SHA256SUMS
python scripts/audit.py scope
python scripts/repeat.py table2
python scripts/timing.py
python scripts/audit.py live
python scripts/repeat.py table6
python scripts/repeat.py table7
python scripts/repeat.py figure2
python scripts/audit.py vampi
python scripts/audit.py todo
python scripts/audit.py boundary
```

CSV files go to `out/`. The figure command draws the earlier Figure 2 layout. The regression timing selects the first valid full and reduced pair in each frozen round. The separate VAmPI result that drops multi agent round two is outside the command set. The Boundary count checks consistency within each cell and compares the grouped totals with saved values.

The abstract's range of 3 to 23 groups on single agent PetStore and scope count of four unrun suites on two services are saved only, and the tied group recount covers only the Restful Booker single agent cell.

## Archive checks

Place `restcov.py` from RESTCov commit db317405ee48a8e8a33df814dd3d50bc5dbde469 at `../RESTCov/restcov.py`. See [RESTCOV.txt](provenance/RESTCOV.txt) for its SHA256. The exact RESTCov revision for every original measurement is unknown. [RESTCov source](https://github.com/2tolgahan2/RESTCov/tree/db317405ee48a8e8a33df814dd3d50bc5dbde469)

Place the three descriptions in `../descriptions` using the exact ZIP members, local names and hashes in [descriptions.json](provenance/descriptions.json). The public archive may refuse automated downloads. Use the hashes to check a copy downloaded by hand. The ZIP for version 1 has SHA256 `3e6f4da59ce4101c246ef0d4d0641e6dfe46711698bfe9d4b4ce8c413bded877`. [Zenodo archive](https://doi.org/10.5281/zenodo.19251015)

```bash
python3.12 -m venv --without-pip .venv/archives
uv pip install --python .venv/archives/bin/python -r requirements_live.txt
source .venv/archives/bin/activate
python scripts/rescore.py coverage_recordings.tar.gz ../RESTCov/restcov.py
python scripts/sharing.py sharing_recordings.tar.gz ../RESTCov/restcov.py
```

The coverage rescore compares item identities for 671 tests across all eight criteria and writes no file in `out/`. The Share command checks 47 masked item sets, 11 Todo suite ledgers and five Boundary cells with six Random draws. The PetStore EvoMaster Boundary cell uses the accepted replacement recordings. To obtain 855 planned requests and 617 resets for each setting, use `data/sharing/local_share.json` and sum `planned` and `resets` for `barrier` false, keeping the two `rename` settings separate. Equal totals establish no plan membership. The command separately checks 671 tests, 909 recorded requests, 212 refills and 54 cached refills for the plans with renaming on and the barrier off. The archives retain outcomes, exchanges, serving flags, resets, masked final arms and trial counts. Original plan trees and trial choices are absent.

## Tool revisions

The archive checks and Booker scoring use `e5835fd334cf54120d17df6fcaf6bb22ef23c355` on `run-j-eight-criteria`. Booker recording uses `15d5123a32db00a84df9c98522bf3f598c897a44` on `e1-live-rq2`. These branches must stay in the public repository because no tag holds the pins. Fetch the branches before working offline if your clone lacks them. The loader verifies each full commit ID and extracts source with Git archive.

The saved baseline picks trace to `ce90e89ee63f08796c365548b008ab378508663a` on `run-j-baselines` and inserted fault coverage to `97dae5353fa24221c364b65d414faec2e0a361f6` in development. See the [result map](MANIFEST.md) for other recorded revisions.

## Fixtures and Booker

Use Java 21. The synthetic PetStore images and inert fixture values replace original archive material. Saved scores used the original fixtures. Fresh runs use the replacements and can give different verdicts. The large fixture is a grayscale JPEG of 21466 by 16981 pixels. The generator verifies the stored replacement hash before writing and requires a new output file. The [suite ledger](suites/members.csv) records origins, hashes and edits. Reserved email specimens use `example.invalid`. The test login defaults may work on a corresponding local demo.

```bash
java fixtures/LargeFixture.java suites/petstore_single/src/test/java/data/largeImage.jpg
python scripts/booker_live.py check ../RESTCov/restcov.py
```

The Booker check resolves the Java project, inputs and pins in separate processes without starting a service. The loader trims the remote subject definitions and applies [the recorder patch](provenance/booker.patch). The patch enables offline Maven, creates a fresh container name for each arm and uses the returned ID for start, reset and cleanup.

For the optional live run, replace `check` with a new scratch directory path. Set `JAVA_HOME` to Java 21, put Maven and Docker on PATH, load the Booker image from [images.json](services/images.json) and keep loopback ports 3001 and 3002 free. Maven needs its dependencies in the local cache. A pass has zero missing and new items and matching verdicts for all retained tests. The earlier run logged socket resets. Its counts are in the [result map](MANIFEST.md#other-recorded-details). Its wall seconds include Maven preparation. The exact recorder commit of the historical control is unknown. Keep live scratch private.

To compile a suite without running tests, enter its project folder with the Maven dependencies already cached.

```bash
mvn -o -DskipTests test-compile
```

A rebuilt service image can differ from the recorded digest. The historical PetStore image has no recorded registry address. PetStore uses Swagger v2 with `SWAGGER_BASE_PATH` set to `/v2`. VAmPI needs an empty database at reset and Booker needs its seeded store.

## Limits

Header names stay in saved order. Authorization, key and challenge values are masked or empty. The archives retain structure, numeric fields, booleans, empty values and selected enums. Phone and username specimens and selected routes are masked. Clock times, recorded lengths and fixture structure can still link records to logs or tests. Todo uses route aliases. Its header dictionaries cannot establish wire multiplicity. Timing test and container names use aliases or counts. Saved headers contain no cookie fields.

The approach diagram, redrawn Figure 2, paper sources and prior revisions are absent. The unrun Spotify and Google Drive Java folders are `spotify-ACM/single-agent/fixed`, `spotify-ACM/src/test/java/generations`, `google-drive/single-agent/fixed-tests` and `google-drive/src/test/java/generations` under `Reproduction Package/projects/` in the archive. The [result map](MANIFEST.md) lists the missing raw evidence and limits of each result. The study grants are in [replication/LICENSE](LICENSE). See the [notices](NOTICE.md) for separate terms.
