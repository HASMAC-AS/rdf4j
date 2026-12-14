/*
 * Copyright (c) 2026 Eclipse RDF4J contributors.
 * SPDX-License-Identifier: BSD-3-Clause
 */
package org.eclipse.rdf4j.sail.lmdb;

import java.lang.management.ManagementFactory;
import java.nio.file.Path;
import java.util.BitSet;
import java.util.concurrent.TimeUnit;
import org.eclipse.rdf4j.common.transaction.IsolationLevels;
import org.eclipse.rdf4j.model.IRI;
import org.eclipse.rdf4j.model.Statement;
import org.eclipse.rdf4j.model.impl.SimpleValueFactory;
import org.eclipse.rdf4j.repository.RepositoryResult;
import org.eclipse.rdf4j.repository.RepositoryConnection;
import org.eclipse.rdf4j.repository.sail.SailRepository;
import org.eclipse.rdf4j.sail.lmdb.LmdbAdjacencyMemoryAccount.MemoryKind;
import org.eclipse.rdf4j.sail.lmdb.config.DirectAdjacencyMode;
import org.eclipse.rdf4j.sail.lmdb.config.LmdbStoreConfig;

public class HeapRetentionControl {
  static final int COMMITS=12, PIN_FROM=4;
  static final SimpleValueFactory VF=SimpleValueFactory.getInstance();
  static final IRI SEED=VF.createIRI("urn:probe:seed"), P=VF.createIRI("urn:probe:update");
  static void require(boolean ok,String context){if(!ok) throw new AssertionError(context);}
  static void idle(LmdbDirectAdjacencyStore a) {require(a.awaitApplierIdleForTest(45,TimeUnit.SECONDS),"maintenance not idle");}
  static void checkpoint(String tag, LmdbDirectAdjacencyStore a, TripleStore t) throws Exception{
    idle(a);
    System.gc();
    long heap=ManagementFactory.getMemoryMXBean().getHeapMemoryUsage().getUsed();
    var m=a.snapshotMetrics(); var ac=a.memoryAccount(); var l=t.adjacencyCommitLog();
    System.out.printf("SAMPLE,%s,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d%n",
          tag,heap,t.getDataRevision(),a.applierStateForTest().appliedRevision(),l.floorRevision(),l.headRevision(),
          m.activeViews,l.unappliedBytes(),ac.chargedBytes(MemoryKind.PENDING),
          ac.chargedBytes(MemoryKind.RETAINED_PENDING_KEYS),ac.chargedBytes(MemoryKind.RETAINED_SNAPSHOT),
          ac.chargedBytes(MemoryKind.JAVA_METADATA),ac.chargedBytes(MemoryKind.NODE_PREDICATE_JAVA),
          m.overlayGenerationCount,m.overlayMetadataBytes,ac.totalChargedBytes());
  }
  static int index(org.eclipse.rdf4j.model.Value v){
    String s=v.stringValue(); return Integer.parseInt(s.substring(s.lastIndexOf(':')+1));
  }
  public static void main(String[] args) throws Exception{
    boolean hot=args[0].equals("hot"), pin=!args[1].equals("no-pin"); int n=Integer.parseInt(args[2]);
    boolean earlyClose=args[1].equals("touch");
    require(n>COMMITS,"need enough IDs");
    System.setProperty(LmdbDirectAdjacencyOptions.SYNCHRONOUS_MAINTENANCE_PROPERTY,"true");
    var cfg=new LmdbStoreConfig("spoc,posc").setTripleDBSize(536870912).setValueDBSize(268435456).setDirectAdjacencyEnabled(true)
        .setDirectAdjacencyMode(DirectAdjacencyMode.PREFER).setDirectAdjacencyBuildOnStart(false)
        .setDirectAdjacencyMaxBytes(1L<<30).setInitialRunImportEnabled(false);
    var sail=new LmdbStore(Path.of(args[3]).toFile(),cfg); var repo=new SailRepository(sail);repo.init();
    try {
      var b=sail.getBackingStore();var a=b.directAdjacencyStore();var t=b.getTripleStore();
      IRI[] s=new IRI[n],o=new IRI[n];
      for(int i=0;i<n;i++){s[i]=VF.createIRI("urn:probe:s:"+i);o[i]=VF.createIRI("urn:probe:o:"+i);}
      try(var write=repo.getConnection()){
        write.begin(IsolationLevels.SERIALIZABLE);
        for(int i=0;i<n;i++) write.add(s[i],SEED,o[i]);
        write.add(VF.createIRI("urn:probe:warm:s"),P,VF.createIRI("urn:probe:warm:o"));
        write.commit();
      }
      require(a.buildNowForTest(),"build not ready");
      System.out.println("SAMPLE,stage,heap,data,applied,floor,head,views,unapplied,pending,retained_keys,retained_snapshot,java_metadata,node_predicate_java,overlays,overlay_metadata,total_accounted");
      checkpoint("base",a,t);
      RepositoryConnection rc=null; RepositoryResult<Statement> held=null; long first=-1;
      try(var write=repo.getConnection()){
        for(int c=0;c<COMMITS;c++){
          write.begin(IsolationLevels.SERIALIZABLE);
          for(int i=0;i<n;i++) if(hot)write.add(s[c],P,o[i]);else write.add(s[i],P,o[(i+c)%n]);
          write.commit();
          if(c+1==PIN_FROM && pin){
            long hits=a.snapshotMetrics().lookupHits;
            rc=repo.getConnection();rc.begin(IsolationLevels.SNAPSHOT_READ);
            held=rc.getStatements(s[0],P,null,false);
            first=index(held.next().getObject());
            require(a.snapshotMetrics().activeViews>0&&a.snapshotMetrics().lookupHits>hits,"held iterator must use adjacency");
            if(earlyClose){held.close();held=null;rc.commit();rc.close();rc=null;}
          }
          if(c+1==PIN_FROM)checkpoint("commit4",a,t);
        }
        checkpoint("commit12_before_close",a,t);
        if(held!=null){
          require(first>=0 && first<(hot?n:PIN_FROM),"old first row");
          held.close();held=null;rc.commit();rc.close();rc=null;
        }
        checkpoint("commit12_after_close",a,t);
      } finally { if(held!=null)held.close();if(rc!=null)rc.close(); }
      BitSet seen=new BitSet(n*COMMITS);
      try(var read=repo.getConnection(); var rows=read.getStatements(null,P,null,false)){
        while(rows.hasNext()){
          var row=rows.next();if(row.getSubject().stringValue().equals("urn:probe:warm:s"))continue;
          int i=index(row.getSubject()),j=index(row.getObject()),c=hot?i:Math.floorMod(j-i,n),k=hot?j:i;
          require(c>=0&&c<COMMITS&&k>=0&&k<n,"unexpected live statement");
          int id=c*n+k;require(!seen.get(id),"duplicate live statement");seen.set(id);
        }
      }
      require(seen.cardinality()==n*COMMITS,"missing live statements");
      System.out.println("ORACLE_OK,"+seen.cardinality()+",lookup="+a.snapshotMetrics().lookupHits);
    } finally {repo.shutDown();}
  }
}
