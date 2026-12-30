import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";

import { ThemeProvider } from "@/theme/ThemeProvider";
import { ShortTermResearchPage } from "./ShortTermResearchPage";

function withProviders(node: React.ReactElement, routerEntries: string[] = ["/short-term"]) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return (
    <ThemeProvider>
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={routerEntries}>{node}</MemoryRouter>
      </QueryClientProvider>
    </ThemeProvider>
  );
}

describe("ShortTermResearchPage AI 短线推荐入口", () => {
  it("默认落地 AI 短线推荐，只保留 AI 短线推荐与高位接力两个页签", () => {
    const html = renderToStaticMarkup(withProviders(<ShortTermResearchPage />));
    expect(html).toContain('id="research-tab-ai"');
    expect(html).toMatch(/<button id="research-tab-ai"[^>]*aria-selected="true"/);
    expect(html).toContain('id="research-tab-high-relay"');
    expect(html).toContain("AI 短线推荐");
    expect(html).not.toContain('id="research-tab-j12"');
    expect(html).not.toContain('id="research-tab-fanbao"');
    expect(html).not.toContain('id="research-tab-overview"');
  });

  it("一接二/断板反包/旧总览书签不 404，回落 AI 短线推荐", () => {
    for (const legacy of ["j12", "fanbao", "overview", "erbo"]) {
      const html = renderToStaticMarkup(
        withProviders(<ShortTermResearchPage />, [`/short-term?research=${legacy}`]),
      );
      expect(html).toMatch(/<button id="research-tab-ai"[^>]*aria-selected="true"/);
    }
  });

  it("research=high-relay 仍可正常进入高位接力", () => {
    const html = renderToStaticMarkup(
      withProviders(<ShortTermResearchPage />, ["/short-term?research=high-relay"]),
    );
    expect(html).toMatch(/<button id="research-tab-high-relay"[^>]*aria-selected="true"/);
    expect(html).toContain("高位接力");
  });
});
