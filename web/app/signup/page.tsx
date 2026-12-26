import { AuthForm } from "@/components/auth-form";

export const metadata = { title: "Sign up · Haggle" };

export default function SignupPage() {
  return <AuthForm mode="signup" />;
}
