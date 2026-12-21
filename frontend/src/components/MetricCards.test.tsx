import { render } from "@testing-library/react";
import { Users } from "lucide-react";
import { describe, expect, it } from "vitest";
import { MetricTile } from "./MetricTile";
import { StatCard } from "./StatCard";
import { DonutChart } from "./charts/DonutChart";

function expectTextBefore(container: HTMLElement, first: string, second: string) {
  const content = container.textContent ?? "";
  expect(content.indexOf(first)).toBeGreaterThanOrEqual(0);
  expect(content.indexOf(first)).toBeLessThan(content.indexOf(second));
}

describe("dashboard metric cards", () => {
  it("shows a MetricTile value before its label", () => {
    const { container } = render(<MetricTile label="Assigned clients" value={7} />);

    expectTextBefore(container, "7", "Assigned clients");
  });

  it("shows a StatCard value before its label", () => {
    const { container } = render(<StatCard icon={Users} label="Active users" value={12} />);

    expectTextBefore(container, "12", "Active users");
  });

  it("shows a donut chart total before its center label", () => {
    const { container } = render(
      <DonutChart centerLabel="Organizations" data={[{ label: "Active", value: 3 }]} />,
    );

    expectTextBefore(container, "3", "Organizations");
  });
});
