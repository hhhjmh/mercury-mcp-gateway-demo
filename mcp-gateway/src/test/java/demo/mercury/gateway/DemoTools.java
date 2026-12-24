package demo.mercury.gateway;

final class DemoTools {
    static final ToolCatalog.ToolRef RESEARCH = new ToolCatalog.ToolRef("mercury-research", "queryResult");
    static final ToolCatalog.ToolRef CUSTOMER = new ToolCatalog.ToolRef("mercury-customer", "queryCustomer");
    static final java.util.List<ToolCatalog.ToolRef> TOOLS = java.util.List.of(RESEARCH, CUSTOMER);
}
