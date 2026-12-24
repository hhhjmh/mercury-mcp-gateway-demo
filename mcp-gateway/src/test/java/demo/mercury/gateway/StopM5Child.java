package demo.mercury.gateway;

import javax.management.ObjectName;
import javax.management.remote.JMXConnectorFactory;
import javax.management.remote.JMXServiceURL;
import com.sun.tools.attach.VirtualMachine;

/** M7 fixture helper. Only attach to a test process bearing our unique launch marker. */
public final class StopM5Child {
    public static void main(String[] args) throws Exception {
        var vm = VirtualMachine.attach(args[0]);
        String url;
        try {
            if (!args[1].equals(vm.getSystemProperties().getProperty("mercury.m5.child"))) {
                throw new IllegalArgumentException("Not an M5 child");
            }
            url = vm.startLocalManagementAgent();
        } finally {
            vm.detach();
        }
        try (var connection = JMXConnectorFactory.connect(new JMXServiceURL(url))) {
            connection.getMBeanServerConnection().invoke(
                    new ObjectName("org.springframework.boot:type=Admin,name=SpringApplication"),
                    "shutdown", new Object[0], new String[0]);
        }
    }
}
