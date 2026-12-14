// SPDX-License-Identifier: BSD-3-Clause
package org.eclipse.rdf4j.sail.lmdb;
import org.eclipse.rdf4j.sail.lmdb.config.LmdbStoreConfig;
import org.eclipse.rdf4j.repository.sail.SailRepository;
import org.eclipse.rdf4j.repository.RepositoryConnection;
import org.eclipse.rdf4j.common.transaction.IsolationLevels;
import org.eclipse.rdf4j.query.*;
import org.eclipse.rdf4j.query.explanation.*;
import org.eclipse.rdf4j.model.*;
import java.io.*;
import java.nio.file.*;
import java.util.*;
import java.util.concurrent.TimeUnit;
import java.lang.management.*;
import java.security.MessageDigest;
import java.util.concurrent.atomic.AtomicLong;

public final class EquivalentPatterns {
 static final int K=32;
 static final String PRE="PREFIX e: <urn:eq:>\n";
 static final String SEL="?s e:flag e:yes .";
 static final String[] SHAPES={"star","chain","group"};
 static final String[] VARIANTS={"base","reverse","project"};
 static final String ORDER="bpr prb rbp brp rpb pbr";
 static final String LABELS="bpr";
 static int bucket(int i) {return (i*7+i/32)%23;}
 static boolean selected(int i,int n){ return i%(n/K)==0; }
 static String query(String shape, int v) {
   boolean group=shape.equals("group"), chain=shape.equals("chain");
   String proj=group?"?bucket (COUNT(?tag) AS ?count)":"?s ?bucket";
   String b=chain?"?s e:edge ?dest .":"?s e:bucket ?bucket .";
   String c=chain?"?dest e:bucket ?bucket .":"?s e:tag ?tag .";
   String pattern=switch(v){
     case 0 -> SEL+" "+b+" "+c;
     case 1 -> c+" "+b+" "+SEL;
     case 2 -> SEL+" { SELECT ?s ?bucket "+(chain?"?dest":"?tag")+" WHERE { "+b+" "+c+" } }";
     default -> throw new IllegalArgumentException();
   };
   return PRE+"SELECT "+proj+" WHERE { "+pattern+" }"+(group?" GROUP BY ?bucket":"");
 }
 static LmdbStoreConfig config(boolean nat) {
   return new LmdbStoreConfig().setForceSync(false).setTripleDBSize(128L<<20).setValueDBSize(128L<<20)
      .setNativeEvaluationEnabled(nat).setDirectAdjacencyEnabled(nat).setDirectAdjacencyMaxBytes(256L<<20);
 }
 static void seed(File dir,int n) throws Exception {
   var repo=new SailRepository(new LmdbStore(dir,config(false)));repo.init();
   try(var c=repo.getConnection()){
     var vf=c.getValueFactory();
     IRI g=vf.createIRI("urn:eq:flag"),y=vf.createIRI("urn:eq:yes"),p=vf.createIRI("urn:eq:bucket"),q=vf.createIRI("urn:eq:tag"),h=vf.createIRI("urn:eq:edge");
     IRI t0=vf.createIRI("urn:eq:t0"),t1=vf.createIRI("urn:eq:t1");
     c.begin(IsolationLevels.NONE);
     for(int i=0;i<n;i++){
       var s=vf.createIRI("urn:eq:s"+i);
       c.add(s,p,vf.createIRI("urn:eq:b"+bucket(i)));
       c.add(s,q,t0);c.add(s,q,t1);
       c.add(s,h,vf.createIRI("urn:eq:s"+((i+1)%n)));
       c.add(s,h,vf.createIRI("urn:eq:s"+((i+17)%n)));
       if(selected(i,n))c.add(s,g,y);
     }
     c.commit();
     if(c.size()!=5L*n+K)throw new AssertionError("statement count "+c.size());
   }finally{repo.shutDown();}
   var props=new StoreProperties(dir);
   if(!props.load() || !"8".equals(props.getVersion()))throw new AssertionError("need format 8");
 }
 static String row(int s,int bucket){return "s=I:urn:eq:s"+s+";bucket=I:urn:eq:b"+bucket;}
 static String group(int b,long value){return "bucket=I:urn:eq:b"+b+";count=L:http://www.w3.org/2001/XMLSchema#integer:"+value;}
 static Map<String,Integer> expected(String shape,int n){
   var out=new TreeMap<String,Integer>();int[] counts=new int[23];
   for(int i=0;i<n;i++)if(selected(i,n)){
     if(shape.equals("group"))counts[bucket(i)]+=2;
     else if(shape.equals("star"))out.merge(row(i,bucket(i)),2,Integer::sum);
     else for(int delta: new int[]{1,17})out.merge(row(i,bucket((i+delta)%n)),1,Integer::sum);
   }
   if(shape.equals("group"))for(int i=0;i<counts.length;i++)if(counts[i]>0)out.put(group(i,counts[i]),1);
   return out;
 }
 static String term(Value v){
   if(v instanceof IRI i)return "I:"+i.stringValue();
   if(v instanceof Literal l && l.getLanguage().isEmpty())return "L:"+l.getDatatype().stringValue()+":"+l.getLabel();
   throw new AssertionError("unexpected term "+v);
 }
 static String key(BindingSet s,boolean group){
   if(s.size()!=2)throw new AssertionError("expected two columns: "+s);
   if(group)return "bucket="+term(s.getValue("bucket"))+";count="+term(s.getValue("count"));
   return "s="+term(s.getValue("s"))+";bucket="+term(s.getValue("bucket"));
 }
 static String hash(Map<String,Integer> bag)throws Exception{
   return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(bag.toString().getBytes(java.nio.charset.StandardCharsets.UTF_8)));
 }
 static final com.sun.management.ThreadMXBean THREAD=(com.sun.management.ThreadMXBean)ManagementFactory.getThreadMXBean();
 static long allocated(){return THREAD.getTotalThreadAllocatedBytes();}
 static final List<GarbageCollectorMXBean> GCS=ManagementFactory.getGarbageCollectorMXBeans();
 static long gc(){long r=0;for(var b:GCS)r+=b.getCollectionCount();return r;}
 static AtomicLong counter(String name){
   try{
    int dot=name.indexOf('.');
    var f=Class.forName("org.eclipse.rdf4j.sail.lmdb.evaluation."+name.substring(0,dot)).getDeclaredField(name.substring(dot+1));
    f.setAccessible(true);return (AtomicLong)f.get(null);
   }catch(Exception ex){throw new RuntimeException(ex);}
 }
 static final AtomicLong[] SPILLS={counter("NativeSpillSort.SPILL_RUNS"),counter("NativeSpillSort.SPILLED_ROWS"),counter("NativeRuntimeValueSpill.CREATED"),counter("NativeExpressionDomain.SPILL_FILES_CREATED"),counter("NativeBoundedReducerValues.SPILL_FILES_CREATED")};
 static long[] snapshot(LmdbStore store,boolean nat){
   long[] a=new long[8];
   if(nat){var m=store.getBackingStore().directAdjacencyStore().snapshotMetrics();a[0]=m.lookupHits;a[1]=m.exactMisses;a[2]=m.plannerStatsHits;}
   for(int i=0;i<SPILLS.length;i++)a[i+3]=SPILLS[i].get();
   return a;
 }
 static void route(GenericPlanNode plan,Set<String> seen){
    if(plan==null)return;
    String v=plan.getStringMetricActual("nativeExecutionPath");if(v!=null)seen.add(v);
    if(plan.getPlans()!=null)for(var p:plan.getPlans())route(p,seen);
 }
 static void run(LmdbStore store,RepositoryConnection c,boolean nat,int n,String shape,int variant,int round,int order,PrintWriter csv)throws Exception{
    String v=VARIANTS[variant],q=query(shape,variant);
    var t=c.prepareTupleQuery(q); t.setMaxExecutionTime(50);
    var oracle=expected(shape,n);var bag=new TreeMap<String,Integer>();
    boolean group=shape.equals("group");
    long[] before=snapshot(store,nat);
    int count=0;
    long gc0=gc(),a0=allocated(),first=0,start=System.nanoTime();
    try(var rs=t.evaluate()){
       while(rs.hasNext()){
          var key=key(rs.next(),group);
          bag.merge(key,1,Integer::sum);
          if(++count==1)first=System.nanoTime();
       }
    }
    long end=System.nanoTime(),bytes=allocated()-a0,gcs=gc()-gc0;
    long[] after=snapshot(store,nat);
    if(!bag.equals(oracle))throw new AssertionError("Mismatch "+shape+" "+v+" got "+bag+" wanted "+oracle);
    if(round>=0){
      csv.print((nat?"native":"generic")+","+n+","+shape+","+v+","+round+","+order+","+count+","+bag.size()+","+hash(bag)+","+(first-start)+","+(end-start)+","+bytes+","+gcs);
      for(int i=0;i<after.length;i++)csv.print(","+(after[i]-before[i]));
      csv.println();csv.flush();
    }
 }
 static void measure(File dir,Path out,int n,boolean nat,int rounds,int warm,int offset,PrintWriter csv)throws Exception{
   var store=new LmdbStore(dir,config(nat));var repo=new SailRepository(store);repo.init();
   try(var c=repo.getConnection()){
     if(nat && !store.awaitDirectAdjacencyReady(90,TimeUnit.SECONDS))throw new AssertionError("adjacency not ready: "+store.getDirectAdjacencyReadinessDescription());
     if(store.isNativeQueryEngineEnabled()!=nat)throw new AssertionError("unexpected native mode");
     if(c.size()!=5L*n+K)throw new AssertionError("post-reopen statement count");
     System.out.printf(Locale.ROOT,"Ready mode=%s subjects=%d statements=%d%n",nat?"native":"generic",n,c.size());
     var perms=ORDER.split(" ");
     for(int round=nat?-warm:0;round<(nat?rounds:1);round++){
       for(int i=0;i<3;i++){
         int shapeIndex=Math.floorMod(i+round+offset,3);
         var shape=SHAPES[shapeIndex];String perm=perms[Math.floorMod(round+shapeIndex+offset,6)];
         for(int j=0;j<3;j++){
            int v=switch(perm.charAt(j)){case 'b'->0;case 'r'->1;default->2;};
            run(store,c,nat,n,shape,v,round,j,csv);
         }
       }
     }
     if(nat)for(String shape:SHAPES)for(int v=0;v<3;v++){
       String suffix=n+"-"+shape+"-"+VARIANTS[v];
       String q=query(shape,v);Files.writeString(out.resolve(shape+"-"+VARIANTS[v]+".rq"),q+"\n");
       var plan=c.prepareTupleQuery(q).explain(Explanation.Level.Telemetry);
       var seen=new LinkedHashSet<String>();route(plan.toGenericPlanNode(),seen);
       Files.writeString(out.resolve(suffix+".json"),plan.toJson());
       System.out.println(suffix+" route "+seen);
     }
   }finally{repo.shutDown();}
 }
 public static void main(String[] args)throws Exception{
   var out=Files.createDirectories(Path.of(args[0]));var db=Path.of(args[1]);Files.createDirectories(db);
   int rounds=Integer.parseInt(args[2]),warm=Integer.parseInt(args[3]),offset=Integer.parseInt(args[4]);
   if(!THREAD.isThreadAllocatedMemorySupported()||!THREAD.isThreadAllocatedMemoryEnabled())throw new AssertionError("allocated memory counters required");
   System.out.println("JVM "+Runtime.version()+" CPUs "+Runtime.getRuntime().availableProcessors()+" heap "+Runtime.getRuntime().maxMemory());
   try(var csv=new PrintWriter(Files.newBufferedWriter(out.resolve("samples.csv")))){
      csv.println("engine,n,shape,variant,round,order,rows,keys,sha256,first_ns,elapsed_ns,jvm_alloc_bytes,gcs,adj_hits,adj_misses,planner_stats_hits,sort_spill_runs,sort_spill_rows,runtime_value_spill_files,expression_spill_files,reducer_spill_files");
      for(int i=5;i<args.length;i++){
         int n=Integer.parseInt(args[i]);if(n<128 || n%K!=0)throw new IllegalArgumentException("invalid scale");
         var dir=Files.createTempDirectory(db,"eq-"+n+"-").toFile();
         seed(dir,n);measure(dir,out,n,false,1,0,offset,csv);measure(dir,out,n,true,rounds,warm,offset,csv);
      }
      if(csv.checkError())throw new IOException("CSV failed");
   }
 }
}
