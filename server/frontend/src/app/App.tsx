import { createBrowserRouter, RouterProvider } from "react-router-dom";
import { appBasePath } from "@/lib/basePath";
import { appRoutes } from "./appRoutes";

const router = createBrowserRouter(appRoutes, { basename: appBasePath || "/" });
if (import.meta.hot) import.meta.hot.dispose(() => router.dispose());

export const App = () => <RouterProvider router={router} />;
