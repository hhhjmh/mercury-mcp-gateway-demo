import java.nio.file.Path;
import java.sql.*;
import java.util.Locale;

/** Only query closed, disposable copies. Never export payloads, notes or owner names. */
public class InspectD {
    static void read(String path, String... queries) throws Exception {
        String url="jdbc:h2:file:"+Path.of(path).toAbsolutePath()+";IFEXISTS=TRUE;ACCESS_MODE_DATA=r";
        try (var c=DriverManager.getConnection(url,"sa","");var s=c.createStatement()) {
            if (!c.isReadOnly()) throw new IllegalStateException("Read-only copy required");
            for (String q:queries) {
                try (var r=s.executeQuery("SELECT "+q)) {
                    String table=q.split(" FROM ")[1].split(" ")[0];
                    while(r.next()) {
                        StringBuilder row=new StringBuilder(table);
                        for(int i=1;i<=r.getMetaData().getColumnCount();i++) {
                            String value=r.getString(i);
                            if(value!=null) row.append("\t").append(r.getMetaData().getColumnLabel(i)
                                .toLowerCase(Locale.ROOT)).append("=").append(value);
                        }
                        System.out.println(row);
                    }
                }
            }
        }
    }
    public static void main(String[] args) throws Exception {
        read("control","draft_revision,published_version,published_draft_revision,workflow FROM permission_state",
            "server_id,department,discovered FROM service_asset",
            "server_id,tool_name,review_status,discovered FROM tool_asset",
            "version,published_at FROM permission_versions ORDER BY version",
            "policy_version,server_id,department FROM version_owner",
            "revision,stage,actor FROM policy_review ORDER BY event_id",
            "event_id,recorded_at,request_id,actor,department,operation,server_id,tool_name,revision,policy_version,outcome,reason,event_kind,previous_version,reviewer,publisher,application,subject_type,subject_ref,key_id FROM management_audit ORDER BY event_id");
        read("calls","recorded_at,trace_id,request_id,parent_id,downstream_id,application,kind,subject_ref,key_id,server_id,tool_name,policy_version,stage,dispatched,outcome,executed FROM call_audit ORDER BY recorded_at");
    }
}
