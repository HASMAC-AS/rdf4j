// SPDX-License-Identifier: BSD-3-Clause
package org.eclipse.rdf4j.sail.lmdb;
import static org.eclipse.rdf4j.sail.lmdb.EquivalentPatterns.*;
import org.eclipse.rdf4j.repository.sail.SailRepository;
import org.eclipse.rdf4j.query.explanation.Explanation;
import org.eclipse.rdf4j.query.QueryExecutionPolicy.GraphJoinOptimization;
import java.io.*;
import java.nio.file.*;
import java.util.concurrent.TimeUnit;

/** Same query text, two policies, ABBA reopen. A diagnostic, not a proposed default. */
public final class Policy {
 public static void main(String[] args)throws Exception{
   int n=8192;
   Path out=Files.createDirectories(Path.of(args[0])),db=Files.createDirectories(Path.of(args[1]));
   var dir=Files.createTempDirectory(db,"policy-").toFile();
   seed(dir,n);
   try(var csv=new PrintWriter(Files.newBufferedWriter(out.resolve("policy.csv")))){
     csv.println("engine,n,shape,variant,round,period,rows,keys,sha256,first_ns,elapsed_ns,jvm_alloc_bytes,gcs,adj_hits,adj_misses,planner_stats_hits,sort_spill_runs,sort_spill_rows,runtime_value_spill_files,expression_spill_files,reducer_spill_files");
     int period=0;
     for(var mode:new GraphJoinOptimization[]{GraphJoinOptimization.AUTO, GraphJoinOptimization.FORCE_INDEPENDENT,
         GraphJoinOptimization.FORCE_INDEPENDENT, GraphJoinOptimization.AUTO}){
       var conf=config(true);
       conf.setGraphJoinOptimization(mode);
       var store=new LmdbStore(dir,conf);var repo=new SailRepository(store);repo.init();
       try(var c=repo.getConnection()){
         if(!store.awaitDirectAdjacencyReady(90,TimeUnit.SECONDS)||!store.isNativeQueryEngineEnabled()||c.size()!=5L*n+K)
            throw new AssertionError("config or size");
         for(int i=-2;i<4;i++)run(store,c,true,n,"chain",2,i,period,csv);
         var x=c.prepareTupleQuery(query("chain",2));x.setMaxExecutionTime(50);
         Files.writeString(out.resolve(period+"-"+mode+".json"),x.explain(Explanation.Level.Telemetry).toJson());
         period++;
       }finally{repo.shutDown();}
     }
     if(csv.checkError())throw new IOException("CSV failed");
   }
 }
}
