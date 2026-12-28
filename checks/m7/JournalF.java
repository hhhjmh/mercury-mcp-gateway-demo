package demo.mercury.gateway;

import java.nio.file.Path;
import java.sql.*;
import java.time.*;
import java.util.*;
import com.fasterxml.jackson.databind.ObjectMapper;
import demo.mercury.permission.AuditQuery;

/** Synthetic stopped-history fixture. Expected ownership is generated without invoking SQL. */
public final class JournalF {
    static final Instant BASE = Instant.parse("2024-05-01T00:00:00Z");
    static final ObjectMapper JSON = new ObjectMapper();
    record Event(int tick, int admission, String id, String trace, String stage, String tool) {
        String key() { return id + "/" + stage; }
    }
    static final List<Event> data = new ArrayList<>();
    static void check(boolean b) { if (!b) throw new AssertionError(); }
    static void populate(Connection db, int n) throws Exception {
        db.setAutoCommit(false);
        data.clear();
        try (var sql = db.createStatement()) { sql.executeUpdate("DELETE FROM call_audit"); }
        try (var insert = db.prepareStatement("""
                INSERT INTO call_audit(recorded_at,request_id,trace_id,stage,environment,ns,server_id,tool_name,policy_version)
                VALUES(?,?,?,?,'local','public','fixture',?,1)
                """)) {
            for (int i=0; i<n; i++) {
                int tick = i*3;
                boolean orphan = i%29==0, mismatch = i%31==0;
                for (String stage: List.of("ADMITTED","DISPATCHED","COMPLETED")) {
                    boolean admission = stage.equals("ADMITTED");
                    if (admission && orphan) continue;
                    String trace = (!admission && mismatch ? "other" : "t")+i;
                    var e = new Event(tick + (admission ? 0 : stage.equals("DISPATCHED") ? 1 : 2),
                            !admission && (orphan || mismatch) ? -1 : tick,
                            "r"+i, trace, stage, i%2==0 ? "left":"right");
                    data.add(e);
                    insert.setObject(1,BASE.plusMillis(e.tick).atOffset(ZoneOffset.UTC));
                    insert.setString(2,e.id);
                    insert.setString(3,e.trace);
                    insert.setString(4,stage);
                    insert.setString(5,e.tool);
                    insert.addBatch();
                }
                if (i%1000==999) insert.executeBatch();
            }
            insert.executeBatch();
        }
        db.commit();
        db.setAutoCommit(true);
        Collections.reverse(data);
    }
    static void test(Connection db, AuditJournal journal, int n, int since, String kind, int page) throws Exception {
        String tool = kind.equals("tool") ? "left":null;
        int low = kind.equals("time") ? n*2:0;
        String trace = kind.equals("trace") ? "t"+(n-1):null;
        String id = kind.equals("request") ? "r"+(n-1):null;
        var filter = new AuditQuery(low>0 ? BASE.plusMillis(low):null,null,null,null,"fixture",tool,
                null,null,null,trace,id,null,page,null,null,null);
        var request = new AuditQuery.Calls(filter,"local","public",since<0 ? null:BASE.plusMillis(since));
        var want = data.stream().filter(e -> e.admission>=since && e.tick>=low
                && (trace==null || trace.equals(e.trace)) && (id==null || id.equals(e.id))
                && (tool==null || tool.equals(e.tool))).skip((page-1)*20L).limit(21).map(Event::key).toList();
        List<Object> args = new ArrayList<>();
        String plan;
        try (var ps = db.prepareStatement("EXPLAIN "+AuditJournal.querySql(request,args))) {
            for (int i=0; i<args.size(); i++) ps.setObject(i+1,args.get(i));
            try (var rs = ps.executeQuery()) { check(rs.next()); plan=rs.getString(1); }
        }
        long[] times = new long[5];
        for (int i=0; i<times.length; i++) {
            long start=System.nanoTime();
            var result=journal.query(request);
            times[i]=(System.nanoTime()-start)/1000;
            var got=result.items().stream().map(o -> (Map<?,?>)o)
                    .map(m -> m.get("request_id")+"/"+m.get("stage")).toList();
            check(result.page()==page && result.more()==(want.size()>20) && got.equals(want.stream().limit(20).toList()));
        }
        System.out.println("F "+JSON.writeValueAsString(Map.of("requests",n,"rows",data.size(),"owned",since,
                "filter",kind,"page",page,"expectedWithLookahead",want,"plan",plan,"us",times)));
    }
    public static void main(String[] args) throws Exception {
        String path=Path.of("fixture").toAbsolutePath().toString();
        var journal = new AuditJournal("",path);
        journal.start();
        try (var db=DriverManager.getConnection("jdbc:h2:file:"+path+";DB_CLOSE_ON_EXIT=FALSE;WRITE_DELAY=0;TRACE_LEVEL_FILE=0","sa","")) {
            for (int i=0; i<200 && !Boolean.TRUE.equals(journal.status().get("ready")); i++) Thread.sleep(50);
            check(Boolean.TRUE.equals(journal.status().get("ready")));
            for (int n: new int[]{100,1000,10000}) {
                populate(db,n);
                for (int since: new int[]{-1,0,n/2+1,n+1}) {
                    for (String kind: List.of("server","tool","time","trace","request")) {
                        test(db,journal,n,since,kind,1);
                        if (!Set.of("trace","request").contains(kind)) test(db,journal,n,since,kind,1+n/25);
                    }
                }
            }
        } finally { journal.close(); }
    }
}
