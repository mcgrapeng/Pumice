import { Navigate, Route, Routes } from "react-router";
import { AppShell } from "@/components/AppShell";
import { FilesPage } from "@/pages/FilesPage";
import { TasksPage } from "@/pages/TasksPage";
import { ReviewPage } from "@/pages/ReviewPage";
import { SettingsPage } from "@/pages/SettingsPage";

/**
 * 应用路由。
 *
 * **为什么是多页而不是单页**：旧版是「顶栏 + 任务台侧栏 + 原文 + 检查器」
 * 挤在同一个视口里——文件管理、审阅、设置三件事抢同一块空间，每件事都
 * 挤得不像样。文件管理（列表/批量/筛选）、审阅（原文↔结果对照）、设置
 * （引擎/健康）是三个不同的任务，该各有自己的页面与 URL。
 *
 * 路由表（对齐 ragflow / paperless 的成熟页面划分）：
 *   /                  → 重定向到 /files
 *   /files             文件库（默认首页）：解析过的文件 + 上传 + 批量 + 筛选
 *   /tasks             任务台：活的队列 + 失败诊断
 *   /jobs/:jobId       审阅页：三栏（原文 | 结果 | 详情），占满视口
 *   /settings          设置：引擎与健康（引擎清单 + 部署自检）
 */
export function App() {
  return (
    <Routes>
      <Route element={<AppShell />}>
        <Route index element={<Navigate to="/files" replace />} />
        <Route path="/files" element={<FilesPage />} />
        <Route path="/tasks" element={<TasksPage />} />
        <Route path="/settings" element={<SettingsPage />} />
      </Route>
      {/* 审阅页不走 AppShell 的侧栏——它要占满整个视口（侧栏收成 rail）。 */}
      <Route path="/jobs/:jobId" element={<ReviewPage />} />
      <Route path="*" element={<Navigate to="/files" replace />} />
    </Routes>
  );
}
