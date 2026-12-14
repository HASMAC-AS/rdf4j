#!/usr/bin/env python3
"""Recompute the summary, verify coverage, compare every recorded bag digest,
and read the bucket/edge counters from executed plans or the committed CSV extract."""
import csv, json, pathlib, statistics, sys, collections
root=pathlib.Path(sys.argv[1] if len(sys.argv)>1 else "results")
def read(p):
    with (root/p).open() as f:return list(csv.DictReader(f))
def med(rs,key,scale=1):
    return statistics.median(int(r[key]) for r in rs)/scale
def nodes(p):
    yield p
    for c in p.get("plans",[]): yield from nodes(c)
def replay(p):
    if not p.exists():
        key=p.relative_to(root).as_posix().removesuffix(".json")
        with (root/"operator-counts.csv").open() as f:
            r=next(r for r in csv.DictReader(f) if r["explain"]==key)
        return (r["join"], *(int(r[k]) if r[k] else None for k in ("bucket_opens","bucket_rows","edge_opens")))
    data=json.loads(p.read_text())
    ns=list(nodes(data))
    def pick(term):
        matches=[n for n in ns if n["type"].startswith("StatementPattern")
                 and any("value=urn:eq:"+term+"," in c["type"] for c in n.get("plans",[]))]
        assert len(matches)==1,(p,term,len(matches))
        return matches[0]
    bucket,edge=pick("bucket"),pick("edge")
    return (next((n.get("algorithm","-") for n in ns if n["type"].startswith("Join")),"-"),
        bucket.get("longMetricsActual",{}).get("openCountActual"),bucket.get("resultSizeActual"),
        edge.get("longMetricsActual",{}).get("openCountActual"))
hashes={}
def check(key,r):
    assert len(r["sha256"])==64
    assert hashes.setdefault(key,r["sha256"])==r["sha256"],(key,r)
print("Fork;N;shape;variant;first_ms;elapsed_ms;alloc_MiB;GCs;median_adj_hits;slower_vs_flat_rounds")
for fork in (1,2):
    base=f"fork{fork}"
    rs=read(base+"/samples.csv")
    assert len(rs)==234
    for r in rs:
        key=int(r["n"]),r["shape"]
        check(key,r)
        assert (int(r["rows"]),int(r["keys"]))=={"star":(64,32),"chain":(64,64),"group":(23,23)}[r["shape"]]
        assert 0<int(r["first_ns"])<=int(r["elapsed_ns"]) and int(r["jvm_alloc_bytes"])>0
    measured=[r for r in rs if r["engine"]=="native"]
    assert all(int(r['adj_hits'])>0 for r in measured)
    print("Spill counter sums", {key:sum(int(r[key]) for r in measured) for key in rs[0] if "spill" in key})
    for n in (1024,8192):
        for sh in ("star","chain","group"):
            for v in ("base","reverse","project"):
                group=[r for r in rs if r["n"]==str(n) and r["shape"]==sh and r["variant"]==v]
                rows=[r for r in group if r["engine"]=="native"]
                assert len(group)==13 and len(rows)==12 and sum(r["engine"]=="generic" for r in group)==1
                assert sorted(int(r["round"]) for r in rows)==list(range(12))
                assert collections.Counter(r["order"] for r in rows)=={"0":4,"1":4,"2":4}
                if v=="base": flat={r["round"]:int(r["elapsed_ns"])for r in rows}
                slower=sum(int(r["elapsed_ns"])>flat[r["round"]]for r in rows)
                print(f'{fork};{n};{sh};{v};{med(rows,"first_ns",1e6):.3f};{med(rows,"elapsed_ns",1e6):.3f};{med(rows,"jvm_alloc_bytes",2**20):.3f};{sum(int(r["gcs"]) for r in rows)};{med(rows,"adj_hits"):g};{slower}')
                p=root/base/f"{n}-{sh}-{v}.json"
                if p.exists():json.loads(p.read_text())
                if sh=="chain" and v=="project": print("  chain projection replay (join, bucket opens, bucket rows, edge opens):",replay(p))
controls=read("controls/controls.csv")
assert len(controls)==40 and len({r["plan"] for r in controls})==40
print("Control: (top join, bucket opens, bucket rows, edge opens); None = unreported, not zero.")
for r in controls:
    k=int(r["k"])
    check((8192,"chain") if k==32 else (8192,"chain",k),r)
    assert int(r["rows"])==2*k
    re=replay(root/"controls"/(r["plan"]+".json"))
    print(r["plan"],re) if r["variant"] in ("swap","project","split") else None
pol=read("policy/policy.csv")
assert len(pol)==16
print("Policy;period;first_ms;elapsed_ms;alloc_MiB;median_adj_hits")
for r in pol:check((8192,"chain"),r)
for i,mode in enumerate(("AUTO","FORCE_INDEPENDENT","FORCE_INDEPENDENT","AUTO")):
    rows=[r for r in pol if int(r["period"])==i]
    assert sorted(int(r["round"]) for r in rows)==[0,1,2,3]
    p=root/"policy"/f"{i}-{mode}.json"
    if p.exists():json.loads(p.read_text())
    print(f'{mode};{i};{med(rows,"first_ns",1e6):.3f};{med(rows,"elapsed_ns",1e6):.3f};{med(rows,"jvm_alloc_bytes",2**20):.3f};{med(rows,"adj_hits"):g}')
print("Validated: 432 main samples, 36 generic checks, 40 controls and 16 policy samples; bag hashes agree.")
