
import {
  BrowserRouter,
  Navigate,
  Route,
  Routes,
} from "react-router";

import { AuthProvider } from "./auth/AuthProvider";
import { useAuth } from "./auth/useAuth";
import ProtectedRoute from "./auth/ProtectedRoute";
import AppLayout from "./layouts/AppLayout";

import LoginPage from "./pages/LoginPage";
import RegisterPage from "./pages/RegisterPage";
import HomePage from "./pages/HomePage";
import HealthRecordPage from "./pages/HealthRecordPage";
import GlucosePage from "./pages/GlucosePage";
import ChatPage from "./pages/ChatPage";
import BloodPressurePage from "./pages/BloodPressurePage";
import "./care.css";
import ProfilePage from "./pages/ProfilePage";

function StartPage() {
  const { token } = useAuth();

  // 인증된 사용자는 홈, 미인증 사용자는 로그인 화면
  return (
    <Navigate
      to={token ? "/home" : "/login"}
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
          <Route path="/records" element={<HealthRecordPage />} />
          <Route path="/glucose" element={<GlucosePage />} />
          <Route path="/blood-pressure" element={<BloodPressurePage />} />
          <Route path="/chat" element={<ChatPage />} />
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
