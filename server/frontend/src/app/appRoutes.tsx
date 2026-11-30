import type { RouteObject } from "react-router-dom";
import { AnalysisPage } from "@/features/analysis/AnalysisPage";
import { DetectionLayout } from "@/features/detection/DetectionLayout";
import { ModelVersionDetailPage } from "@/features/detection/models/VersionDetail";
import { EvaluationDetailPage } from "@/features/detection/evaluations/EvaluationDetail";
import { JobDetailPage } from "@/features/detection/jobs/JobDetail";
import { EvaluationsPage } from "@/features/detection/pages/EvaluationsPage";
import { JobListPage } from "@/features/detection/pages/JobListPage";
import { ModelsPage } from "@/features/detection/pages/ModelsPage";
import { OperationsSettingsPage } from "@/features/detection/pages/OperationsSettingsPage";
import { ReplacePage } from "@/features/detection/pages/ReplacePage";
import { RulesPage } from "@/features/detection/pages/RulesPage";
import { CandidateDetailPage } from "@/features/detection/rules/candidates/CandidateDetailPage";
import { CandidateListPage } from "@/features/detection/rules/candidates/CandidateListPage";
import { ProtocolDetailPage } from "@/features/detection/rules/protocols/ProtocolDetailPage";
import { ProtocolListPage } from "@/features/detection/rules/protocols/ProtocolListPage";
import { ResponseCodeDetailPage } from "@/features/detection/rules/responsecodes/ResponseCodeDetailPage";
import { ResponseCodeListPage } from "@/features/detection/rules/responsecodes/ResponseCodeListPage";
import { NotificationsPage } from "@/features/notifications/NotificationsPage";
import { OperationsPage } from "@/features/operations/OperationsPage";
import { SettingsPage } from "@/features/settings/SettingsPage";
import { AppLayout } from "./AppLayout";
import { paths } from "./routes";
import { AdminGate, HomeRedirect, LegacyRedirect, LoginRoute, NotFoundRoute, SessionGate } from "./SessionRoutes";

/** 폐지한 옛 주소(navigation.md). 새 주소로 replace 이동. */
export const legacyPaths = [
  "/analysis/process-decisions",
  "/detection",
  "/detection/pipeline",
  "/detection/create",
  "/detection/evaluation",
  "/detection/versions",
  "/detection/collection",
] as const;

export const appRoutes: RouteObject[] = [
  { path: paths.login, element: <LoginRoute /> },
  {
    element: <SessionGate />,
    children: [
      {
        element: <AppLayout />,
        children: [
          { path: "/", element: <HomeRedirect /> },
          { path: paths.notifications, element: <NotificationsPage /> },
          { path: paths.operations, element: <OperationsPage /> },
          { path: paths.analysis, element: <AnalysisPage /> },
          { path: "/analysis/d/:decisionId", element: <AnalysisPage /> },
          { path: paths.analysisIncidents, element: <AnalysisPage /> },
          { path: "/analysis/incidents/:incidentId", element: <AnalysisPage /> },
          { path: paths.analysisTrends, element: <AnalysisPage /> },
          { path: "/analysis/trends/:episodeId", element: <AnalysisPage /> },
          { path: paths.settings, element: <SettingsPage /> },
          ...legacyPaths.map((path) => ({ path, element: <LegacyRedirect /> })),
          {
            element: <AdminGate />,
            children: [
              {
                element: <DetectionLayout />,
                children: [
                  { path: paths.detectionOperations, element: <OperationsSettingsPage /> },
                  { path: paths.detectionReplace, element: <ReplacePage /> },
                  { path: paths.detectionJobs, element: <JobListPage /> },
                  { path: "/detection/operations/jobs/:jobId", element: <JobDetailPage /> },
                  { path: paths.detectionRules, element: <RulesPage /> },
                  { path: paths.detectionRuleCandidates, element: <CandidateListPage /> },
                  { path: "/detection/rules/candidates/:candidateId", element: <CandidateDetailPage /> },
                  { path: paths.detectionRuleProtocols, element: <ProtocolListPage /> },
                  { path: "/detection/rules/protocols/:interfaceId", element: <ProtocolDetailPage /> },
                  { path: paths.detectionRuleResponseCodes, element: <ResponseCodeListPage /> },
                  { path: "/detection/rules/response-codes/:code", element: <ResponseCodeDetailPage /> },
                  { path: paths.detectionModels, element: <ModelsPage /> },
                  { path: "/detection/models/:versionId", element: <ModelVersionDetailPage /> },
                  { path: paths.detectionEvaluations, element: <EvaluationsPage /> },
                  { path: "/detection/evaluations/:evaluationId", element: <EvaluationDetailPage /> },
                ],
              },
            ],
          },
          { path: "*", element: <NotFoundRoute /> },
        ],
      },
    ],
  },
];
