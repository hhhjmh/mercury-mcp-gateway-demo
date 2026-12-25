package m7.fixture;

import demo.mercury.starter.*;
import java.nio.file.*;
import java.lang.reflect.Type;
import org.springframework.ai.chat.model.ToolContext;
import org.springframework.ai.tool.annotation.Tool;
import org.springframework.ai.tool.execution.ToolCallResultConverter;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.context.annotation.Bean;

@SpringBootApplication(proxyBeanMethods=false)
public class ErrorProbe {
    public static void main(String[] args) { SpringApplication.run(ErrorProbe.class,args); }
    @Bean DataAccessPolicy scope(){return (ctx,args)->"order-demo".equals(ctx.identity().application());}
    public static class Converter implements ToolCallResultConverter {
        public String convert(Object result, Type type) {
            if ("serialize".equals(result)) throw new IllegalStateException(System.getenv("E_EXCEPTION"));
            return new org.springframework.ai.tool.execution.DefaultToolCallResultConverter().convert(result,type);
        }
    }
    static void record(InvocationContext c,String stage) throws Exception {
        Files.writeString(Path.of("counter"),c.traceId()+" "+c.requestId()+" "+c.policyVersion()+" "+stage+"\n",
            StandardOpenOption.CREATE,StandardOpenOption.APPEND);
    }
    @Tool(description="Count a synthetic business action",resultConverter=Converter.class)
    public String queryOrder(String action,String marker,ToolContext context) throws Exception {
        var c=InvocationContext.from(context);
        record(c,"entered");
        if(action.equals("business"))throw new ToolFailure(ToolFailure.Code.BUSINESS_ERROR);
        if(action.equals("exception"))throw new IllegalStateException(System.getenv("E_EXCEPTION"));
        record(c,"completed");
        return action.equals("serialize")?action:System.getenv("E_RESULT");
    }
}
