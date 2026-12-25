package demo.mercury.gateway;

import java.nio.file.*;
import java.sql.*;
import java.time.*;
import java.util.*;
import demo.mercury.permission.*;
import com.fasterxml.jackson.databind.ObjectMapper;

/** Real bounded writer, synthetic event set, dedicated H2 and deterministic unknown SQL state. */
public class JournalE {
    static final ObjectMapper JSON=new ObjectMapper();
    static final ToolAsset ASSET=new ToolAsset("local","public","fixture","tool");
    static final String DB="blocked/events";
    static final String URL="jdbc:h2:file:"+Path.of(DB).toAbsolutePath()+";DB_CLOSE_ON_EXIT=FALSE;WRITE_DELAY=0;TRACE_LEVEL_FILE=0";
    public static class Fault implements org.h2.api.Trigger {
        static int attempts;
        public void fire(Connection c,Object[] old,Object[] row) throws SQLException {
            if ("unknown".equals(row[2])) { attempts++; throw new SQLException("fixture","ZZ999"); }
        }
    }
    static void check(boolean ok){if(!ok)throw new AssertionError();}
    static void output(String step,Object value)throws Exception{
        System.out.println("E "+JSON.writeValueAsString(Map.of("step",step,"time",Instant.now().toString(),"value",value)));
    }
    static CallAudit event(String id,int width) {
        return new CallAudit(Instant.now(),"trace",id,"parent","a".repeat(width),"application","USER",null,
            ASSET,1,CallAudit.Stage.COMPLETED,true,CallAudit.Outcome.SUCCESS,13,true);
    }
    static void waitFor(AuditJournal j,String key,Object expected)throws Exception{
        long end=System.nanoTime()+120_000_000_000L;
        while(!j.status().get(key).equals(expected)){
            check(System.nanoTime()<end);
            Thread.sleep(30);
        }
    }
    static Set<String> read()throws Exception{
        Set<String> ids=new TreeSet<>();
        try(var db=DriverManager.getConnection(URL,"sa","");var s=db.createStatement();
            var rs=s.executeQuery("select request_id,downstream_id from call_audit")){
            while(rs.next()){
                check(ids.add(rs.getString(1)));
                if(rs.getString(1).equals("boundary"))check(rs.getString(2).equals("a".repeat(128)));
            }
        }
        return ids;
    }
    static void keys() throws Exception {
        var key=new byte[32];new java.security.SecureRandom().nextBytes(key);
        Files.writeString(Path.of("k"),Base64.getEncoder().encodeToString(key));
        Files.writeString(Path.of("short"),"YQ==");
        Files.writeString(Path.of("format"),"!invalid!");
        Files.createDirectory(Path.of("directory"));
        var a=new AuditSubjects("k");
        var refs=new HashSet<String>();
        for(var type:Grant.SubjectType.values())for(String app:List.of("same","other")){
            var ref=a.subject(new Grant(ASSET,app,type,type==Grant.SubjectType.APPLICATION?app:"same",null,null,true));
            check(ref.length()==32 && refs.add(ref));
        }
        for(String file:List.of("absent","directory","format","short")){
            var j=new AuditJournal(file,DB);
            check(new AuditSubjects(file).keyId()==null && j.subject(McpIdentity.applicationOnly("app"))==null);
            output(file,j.status());
        }
        output("domain-separation",refs);
    }
    public static void main(String[] args)throws Exception{
        keys();
        Path gate=Path.of("blocked");
        Files.writeString(gate,"isolated path");
        var j=new AuditJournal("k",DB);
        output("cold",j.status());
        j.start();
        try{
            waitFor(j,"failures",1L);
            for(int i=0;i<4100;i++)j.append(event("q"+i,32));
            output("full",j.status());
            check(j.status().get("queued").equals(4096)&&j.status().get("dropped").equals(4L));
            for(long n=2;n<=4;n++){waitFor(j,"failures",n);output("retry",j.status());}
            Files.delete(gate);
            Files.createDirectory(gate);
            waitFor(j,"ready",true);
            waitFor(j,"queued",0);
            output("drained",j.status());
            try(var c=DriverManager.getConnection(URL,"sa","");var s=c.createStatement()){
                s.execute("CREATE TRIGGER test_failure BEFORE INSERT ON call_audit FOR EACH ROW CALL 'demo.mercury.gateway.JournalE$Fault'");
                j.append(event("q1",32));
                j.append(event("oversize",129));
                j.append(event("unknown",16));
                j.append(event("boundary",128));
                waitFor(j,"permanentFailures",2L);
                waitFor(j,"queued",0);
                check(Fault.attempts==3);
                s.execute("DROP TRIGGER test_failure");
            }
            check(j.status().get("duplicates").equals(1L));
            check(GatewayResults.validId("x".repeat(128))&&!GatewayResults.validId("x".repeat(129))&&!GatewayResults.validId("x y"));
            output("bad-row",j.status());
        } finally{j.close();}
        Set<String> expected=new TreeSet<>(Set.of("boundary"));
        for(int n=0;n<4096;n++)expected.add("q"+n);
        check(expected.equals(read()));
        output("account",Map.of("injected",4104,"persisted",expected.size(),"duplicate",1,"quarantined",2,"dropped",4,"unknownAttempts",Fault.attempts,"unexplained",0));
        var next=new AuditJournal("k",DB);next.start();
        try{waitFor(next,"ready",true);output("restart",next.status());}finally{next.close();}
        check(expected.equals(read()));
        Files.writeString(Path.of("down"),"temporary");
        var stuck=new AuditJournal("k","down/events");
        stuck.start();stuck.append(event("shutdown",32));waitFor(stuck,"failures",1L);
        long start=System.nanoTime();stuck.close();
        long elapsed=(System.nanoTime()-start)/1000000;
        output("undrained",stuck.status());
        check(elapsed>=2900&&stuck.status().get("queued").equals(1));
        output("shutdownMs",elapsed);
        Files.delete(Path.of("down"));
        var recovered=new AuditJournal("k","down/events");recovered.start();
        try{waitFor(recovered,"ready",true);output("cold-after-loss",recovered.status());}finally{recovered.close();}
        try(var c=DriverManager.getConnection("jdbc:h2:file:"+Path.of("down/events").toAbsolutePath()+";ACCESS_MODE_DATA=r;IFEXISTS=TRUE","sa","");var s=c.createStatement();var rs=s.executeQuery("select count(*) from call_audit")){
            check(rs.next()&&rs.getInt(1)==0);
        }
        output("verified-loss",1);
    }
}
