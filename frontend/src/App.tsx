
import {
  BrowserRouter,
  Navigate,
  Route,
  Routes,
} from "react-router";

import { AuthProvider, useAuth } from "./auth/AuthProvider";
import ProtectedRoute from "./auth/ProtectedRoute";
import AppLayout from "./layouts/AppLayout";

import LoginPage from "./pages/LoginPage";
import RegisterPage from "./pages/RegisterPage";
import HomePage from "./pages/HomePage";
import KidneyCdssPage from "./pages/KidneyCdssPage";
import CareHubPage, {
  CardioCarePage,
  ComplicationCarePage,
  GlucosePredictionPage,
} from "./pages/CareHubPage";
import HealthRecordsPage, {
  WearableRegistrationPage,
} from "./pages/HealthRecordsPage";
import GlucosePage from "./pages/GlucosePage";
import TeamGlucosePage from "./pages/TeamGlucosePage";
import BloodPressurePage from "./pages/BloodPressurePage";
import HealthRecordPage from "./pages/HealthRecordPage";
import "./care.css";
import ReviewedMedicalDocumentPage from "./pages/ReviewedMedicalDocumentPage";
import DocumentReviewHistoryPage from "./pages/DocumentReviewHistoryPage";
import StressPage from "./pages/StressPage";
import ConditionPage from "./pages/ConditionPage";
import ChatPage from "./pages/ChatPage";
import MultimodalChatPage from "./pages/MultimodalChatPage";
import ProfilePage from "./pages/ProfilePage";


function StartPage() {
  const { authStatus } = useAuth();

  // Refresh Token으로 로그인 복구가 끝날 때까지 대기
  if (authStatus === "loading") {
    return (
      <div
        role="status"
        aria-live="polite"
        style={{
          display: "flex",
          minHeight: "100vh",
          alignItems: "center",
          justifyContent: "center",
          color: "#168a73",
        }}
      >
        로그인 상태를 확인하고 있습니다...
      </div>
    );
  }

  // 인증 복구 결과에 따라 이동
  return (
    <Navigate
      to={
        authStatus === "authenticated"
          ? "/home"
          : "/login"
      }
      replace
    />
  );
}


function AppRoutes() {
  return (
    <Routes>
      <Route path="/" element={<StartPage />} />

      {/* 누구나 접근 가능한 인증 화면 */}
      <Route path="/login" element={<LoginPage />} />
      <Route path="/register" element={<RegisterPage />} />

      {/* 인증된 사용자만 접근하는 앱 화면 */}
      <Route element={<ProtectedRoute />}>
        <Route element={<AppLayout />}>
          <Route path="/home" element={<HomePage />} />
          <Route path="/diet" element={<KidneyCdssPage />} />
          <Route path="/care" element={<CareHubPage />} />
          <Route path="/care/glucose" element={<GlucosePredictionPage />} />
          <Route path="/care/organs" element={<ComplicationCarePage />} />
          <Route path="/care/organs/kidney" element={<KidneyCdssPage />} />
          <Route path="/care/organs/cardio" element={<CardioCarePage />} />
          <Route path="/records" element={<><HealthRecordPage /><HealthRecordsPage heading={false} /></>} />
          <Route path="/records/glucose" element={<TeamGlucosePage />} />
          <Route path="/records/stress" element={<StressPage />} />
          <Route path="/records/condition" element={<ConditionPage />} />
          <Route path="/glucose" element={<GlucosePage />} />
          <Route path="/blood-pressure" element={<BloodPressurePage />} />
          <Route path="/records/documents" element={<ReviewedMedicalDocumentPage />} />
          <Route path="/records/documents/history/:encounterId?" element={<DocumentReviewHistoryPage />} />
          <Route path="/records/wearables" element={<WearableRegistrationPage />} />
          <Route path="/chat" element={<MultimodalChatPage />} />
          <Route path="/chat/assistant" element={<ChatPage />} />
          <Route path="/chat/record" element={<MultimodalChatPage />} />
          <Route path="/profile" element={<ProfilePage />} />
        </Route>
      </Route>

      <Route path="*" element={<StartPage />} />
    </Routes>
  );
}

export default function App() {
  return (
    <BrowserRouter>
      <AuthProvider>
        <AppRoutes />
      </AuthProvider>
    </BrowserRouter>
  );
}
