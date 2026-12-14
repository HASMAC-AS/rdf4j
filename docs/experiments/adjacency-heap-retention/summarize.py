import csv
from pathlib import Path
root=Path(__file__).resolve().parent
fields=("heap","retained_keys","retained_snapshot","java_metadata","node_predicate_java","overlay_metadata","total_accounted")
rows=[]
for file in sorted(root.glob("*-[12].log")):
    if "-touch-" in file.stem:
        continue
    lines=file.read_text().splitlines()
    samples=list(csv.DictReader([x.removeprefix("SAMPLE,") for x in lines if x.startswith("SAMPLE,")]))
    assert len(samples)==4, (file,len(samples))
    assert sum(x.startswith("ORACLE_OK,192000,") for x in lines)==1,file
    by_stage={row["stage"]:row for row in samples}
    base,before,after=[by_stage[p] for p in ("base","commit12_before_close","commit12_after_close")]
    for phase in (before,after):
        assert phase["data"]==phase["applied"]==phase["head"]==phase["floor"],(file,phase)
        assert int(phase["unapplied"])==0
    assert int(before["views"])==(1 if "-pin-" in file.name and "-no-pin-" not in file.name else 0),file
    assert int(after["views"])==0,file
    data={"arm":file.stem}
    for field in fields:
        a,b,c=[int(x[field]) for x in (base,before,after)]
        data.update({f"{field}_base":a,f"{field}_before_close":b,f"{field}_after_close":c,
            f"{field}_growth_after_close":c-a,f"{field}_released_on_close":b-c})
    rows.append(data)
assert len(rows)==8,len(rows)
with (root/"summary.csv").open("w",newline="") as f:
    w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
for a in rows:
    print(a["arm"],"heap before,after/growth",(a["heap_before_close"],a["heap_after_close"],a["heap_growth_after_close"]),
          "metadata after",a["overlay_metadata_after_close"],
          "retained keys/snapshot released",a["retained_keys_released_on_close"],a["retained_snapshot_released_on_close"])
