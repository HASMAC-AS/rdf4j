// SPDX-License-Identifier: BSD-3-Clause
package org.eclipse.rdf4j.sail.lmdb;
import static org.eclipse.rdf4j.sail.lmdb.EquivalentPatterns.*;
import org.eclipse.rdf4j.repository.sail.SailRepository;
import org.eclipse.rdf4j.query.explanation.Explanation;
import java.io.*;
import java.nio.file.*;
import java.util.*;
import java.util.concurrent.TimeUnit;

/** Untimed controls. Change the number of anchors; toggle adjacency and native independently.
 * Each run checks its result against an independent bag before gathering a separate executed plan. */
public final class Mechanism {
 static final int N=8192;
 static Map<String,String> controls() {
   Map<String,String> qs=new LinkedHashMap<>();
   qs.put("flat",query("chain",0));
   String projected=query("chain",2);
   qs.put("project",projected);
   String edge="?s e:edge ?dest .",bucket="?dest e:bucket ?bucket .";
   qs.put("swap",projected.replace(edge+" "+bucket,bucket+" "+edge));
   qs.put("inside",projected.replace(SEL+" { SELECT","{ SELECT").replace(edge,SEL+" "+edge));
   qs.put("split",PRE+"SELECT ?s ?bucket WHERE { "+SEL+" { SELECT ?s ?dest WHERE { "+edge+" } } "+bucket+" }");
   return qs;
 }
 static Map<String,Integer> filtered(int anchors){
   Map<String,Integer> bag=new TreeMap<>();
   for(int i=0;i<N;i+=N/anchors)for(int j:new int[]{1,17})bag.merge(row(i,bucket((i+j)%N)),1,Integer::sum);
   return bag;
 }
 static void thin(File dir,int k){
   if(k==K)return;
   var repo=new SailRepository(new LmdbStore(dir,config(false)));repo.init();
   try(var c=repo.getConnection()){
     var f=c.getValueFactory();c.begin();
     for(int i=0;i<N;i++) if(selected(i,N) && i%(N/k)!=0)
       c.remove(f.createIRI("urn:eq:s"+i),f.createIRI("urn:eq:flag"),f.createIRI("urn:eq:yes"));
     c.commit();
   }finally{repo.shutDown();}
 }
 static void collect(File dir,Path out,int k,boolean nat,boolean adj,PrintWriter csv)throws Exception {
   var store=new LmdbStore(dir,config(nat).setDirectAdjacencyEnabled(adj));
   var repo=new SailRepository(store);repo.init();
   try(var c=repo.getConnection()){
     if(adj && !store.awaitDirectAdjacencyReady(90,TimeUnit.SECONDS))throw new AssertionError("adjacency not ready");
     if(store.isNativeQueryEngineEnabled()!=nat||c.size()!=5L*N+k)throw new AssertionError("config or size");
     for(var e:controls().entrySet()){
        String q=e.getValue(),v=e.getKey();
        var t=c.prepareTupleQuery(q);t.setMaxExecutionTime(50);
        var bag=new TreeMap<String,Integer>();var before=snapshot(store,adj);
        try(var r=t.evaluate()){while(r.hasNext())bag.merge(key(r.next(),false),1,Integer::sum);}
        var after=snapshot(store,adj);
        if(!bag.equals(filtered(k)))throw new AssertionError("wrong bag "+v+" "+bag);
        String prefix="k"+k+"-native"+nat+"-adj"+adj+"-"+v;
        Files.writeString(out.resolve(v+".rq"),q+"\n");
        var x=c.prepareTupleQuery(q);x.setMaxExecutionTime(50);
        Files.writeString(out.resolve(prefix+".json"),x.explain(Explanation.Level.Telemetry).toJson());
        csv.println(prefix+","+k+","+nat+","+adj+","+v+","+bag.values().stream().mapToInt(i->i).sum()+","+hash(bag)+","+(after[0]-before[0]));
        csv.flush();
     }
   }finally{repo.shutDown();}
 }
 public static void main(String[] args)throws Exception{
   Path out=Files.createDirectories(Path.of(args[0])),db=Files.createDirectories(Path.of(args[1]));
   try(var csv=new PrintWriter(Files.newBufferedWriter(out.resolve("controls.csv")))){
     csv.println("plan,k,native,adj,variant,rows,sha256,adj_hits");
     for(int k:new int[]{8,K}){
        var dir=Files.createTempDirectory(db,"controls-"+k+"-").toFile();
        seed(dir,N);thin(dir,k);
        for(boolean adj:new boolean[]{false,true})for(boolean nat:new boolean[]{false,true})collect(dir,out,k,nat,adj,csv);
     }
     if(csv.checkError())throw new IOException("CSV failed");
   }
 }
}
