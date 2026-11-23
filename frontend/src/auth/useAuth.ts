import { createContext, useContext } from "react";

// FastAPI /api/auth/me 응답 형식
export type AuthMember = {
  member_id: number;
  login_id: string;
  name: string | null;
};

// 다른 컴포넌트에서 사용할 인증 정보
type AuthContextType = {
  token: string | null;
  member: AuthMember | null;
  login: (id: string, password: string) => Promise<void>;
  logout: () => void;
};

export const AuthContext = createContext<AuthContextType | null>(null);

export function useAuth() {
  const context = useContext(AuthContext);

  if (!context) {
    throw new Error(
      "useAuth는 AuthProvider 내부에서 사용해야 합니다.",
    );
  }

  return context;
}
