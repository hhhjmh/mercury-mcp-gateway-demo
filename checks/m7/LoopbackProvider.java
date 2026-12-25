import io.grpc.ServerBuilder;
import io.grpc.ServerProvider;
import io.grpc.netty.shaded.io.grpc.netty.NettyServerBuilder;
import java.net.InetSocketAddress;

/** Nacos lab only. JRaft requests a port without an address. */
public final class LoopbackProvider extends ServerProvider {
    protected boolean isAvailable() { return true; }
    protected int priority() { return 10; }
    protected ServerBuilder<?> builderForPort(int port) {
        return NettyServerBuilder.forAddress(new InetSocketAddress("127.0.0.1", port));
    }
}
