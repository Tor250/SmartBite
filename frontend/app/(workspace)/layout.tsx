import { Suspense } from "react";
import Workspace from "../Workspace";

export default function WorkspaceLayout({ children }: { children: React.ReactNode }) {
  return <Suspense fallback={<main className="page-shell"><p role="status">Загружаем SmartBite…</p></main>}><Workspace>{children}</Workspace></Suspense>;
}
