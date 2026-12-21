import { Tabs } from "@base-ui/react/tabs";
import type { ReactNode } from "react";
import { cn } from "@/lib/utils";

/**
 * Tabs —— 基于 Base UI 的无头 Tabs，按 shadcn/ui 的源码复制式约定封装。
 *
 * shadcn/ui 不是一个 npm 依赖：它把组件源码复制进你的仓库，你拥有它。
 * 这里同理——组件代码在本仓库里，Base UI 只提供无头行为与无障碍：
 * 方向键 / Home / End 导航、焦点管理、aria-selected 与 aria-controls 关联。
 */

export function TabsRoot({
  value,
  onValueChange,
  className,
  children,
}: {
  value?: string;
  onValueChange?: (value: string) => void;
  className?: string;
  children: ReactNode;
}) {
  return (
    <Tabs.Root
      value={value}
      onValueChange={(v: string) => onValueChange?.(v)}
      className={className}
    >
      {children}
    </Tabs.Root>
  );
}

export function TabsList({ className, children }: { className?: string; children: ReactNode }) {
  return <Tabs.List className={cn("flex items-center", className)}>{children}</Tabs.List>;
}

export function TabsTrigger({
  value,
  className,
  children,
}: {
  value: string;
  className?: string;
  children: ReactNode;
}) {
  return (
    <Tabs.Tab value={value} className={className}>
      {children}
    </Tabs.Tab>
  );
}

/**
 * 选中态指示条 —— Base UI 自动定位到当前激活的 tab，
 * 不用自己算位置（这正是它比手写方案强的地方）。
 */
export function TabsIndicator({ className }: { className?: string }) {
  return <Tabs.Indicator className={className} />;
}

export function TabsContent({
  value,
  className,
  children,
}: {
  value: string;
  className?: string;
  children: ReactNode;
}) {
  return (
    <Tabs.Panel value={value} className={className}>
      {children}
    </Tabs.Panel>
  );
}
