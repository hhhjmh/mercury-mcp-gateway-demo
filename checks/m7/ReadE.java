import java.sql.*;
import java.nio.file.*;
import java.util.*;
import com.fasterxml.jackson.databind.ObjectMapper;

/** Only accepts stopped H2 copies in the current lab. Prepares synthetic schemas and exports local evidence. */
public class ReadE {
    static void table(Statement s,String table,String columns) throws Exception {
        try(var r=s.executeQuery("SELECT "+columns+" FROM "+table)){
            var m=r.getMetaData();
            var widths=new TreeMap<String,Integer>();
            for(int i=1;i<=m.getColumnCount();i++)widths.put(m.getColumnName(i).toLowerCase(Locale.ROOT),m.getPrecision(i));
            emit("schema-"+table,widths);
            var types=new TreeMap<String,String>();
            for(int i=1;i<=m.getColumnCount();i++)types.put(m.getColumnName(i).toLowerCase(Locale.ROOT),m.getColumnTypeName(i));
            emit("types-"+table,types);
            while(r.next()){
                var row=new TreeMap<String,String>();
                for(int i=1;i<=m.getColumnCount();i++)
                    row.put(m.getColumnName(i).toLowerCase(Locale.ROOT),r.getString(i));
                emit(table,row);
            }
        }
    }
    static final ObjectMapper json=new ObjectMapper();
    static void emit(String table,Object row)throws Exception{
        System.out.println(json.writeValueAsString(Map.of("table",table,"row",row)));
    }
    public static void main(String[] args)throws Exception{
        Path file=Path.of(args[0]).toAbsolutePath().normalize();
        if(!file.startsWith(Path.of("").toAbsolutePath())||file.toString().contains(";"))throw new AssertionError();
        boolean read=args[1].equals("read");
        String url="jdbc:h2:file:"+file+(read?";IFEXISTS=TRUE;ACCESS_MODE_DATA=r":"")+";TRACE_LEVEL_FILE=0";
        try(var c=DriverManager.getConnection(url,"sa","");var s=c.createStatement()){
            if(!read){
                if(!args[1].equals("fixture"))throw new AssertionError();
                s.execute(Files.readString(Path.of(args[2])));
                return;
            }
            if(!c.isReadOnly())throw new AssertionError();
            for(int i=2;i<args.length;i++){
                String t=args[i];
                if(!Set.of("management_audit","call_audit","permission_versions","permission_state","service_asset","policy_review","version_owner","tool_asset").contains(t))throw new AssertionError();
                table(s,t,switch(t){
                    case "service_asset" -> "server_id,department,owned_since";
                    case "policy_review" -> "revision,stage,actor";
                    case "tool_asset" -> "server_id,tool_name,review_status";
                    default -> "*";
                });
            }
        }
    }
}
