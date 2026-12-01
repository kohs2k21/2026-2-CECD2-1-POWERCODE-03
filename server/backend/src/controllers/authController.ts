import { Request, Response } from "express";
import jwt from "jsonwebtoken";
import bcrypt from "bcryptjs";
import { UserRepository } from "../repository/userRepository.js";
import { JWT_EXPIRES_IN, JWT_SECRET } from "../config/jwt.js";
import { AuthenticatedRequest } from "../middleware/auth.js";
import { JWTPayload } from "../models/user.js";
import { loginThrottle } from "../services/loginThrottle.js";

const userRepository = UserRepository.getInstance();
// 없는 계정에도 같은 비용의 해시 비교를 해 응답 시간으로 계정이 있는지 알 수 없게 한다(어떤 비밀번호와도 맞지 않는 자리 채움 값, 계정 해시와 같은 cost 10).
const PLACEHOLDER_HASH = "$2a$10$Wum31RrSP9piN8ImgeEjUOZNcd71H0EK8UxRuRt6aLZZzu2ieSbbq";

export function registrationDisabled(_req: Request, res: Response): void {
  res.status(410).json({
    code: "registration_disabled",
    message: "Public registration and email verification are disabled.",
  });
}

// Keep the old controller exports as disabled handlers for callers that still import them.
export const sendVerificationCode = registrationDisabled;
export const verifyCode = registrationDisabled;
export const register = registrationDisabled;

export async function login(req: Request, res: Response): Promise<void> {
  try {
    const email = typeof req.body?.email === "string" ? req.body.email : "";
    const password = typeof req.body?.password === "string" ? req.body.password : "";

    if (!email || !password) {
      res.status(400).json({ message: "Email and password are required" });
      return;
    }

    // 로그인 시도 제한(contracts/auth.md): 잠긴 계정은 비밀번호를 확인하지 않고 거절한다(맞는 비밀번호도).
    const retryAfterSeconds = loginThrottle.retryAfterSeconds(email);
    if (retryAfterSeconds > 0) {
      res.set("Retry-After", String(retryAfterSeconds));
      res.status(429).json({
        code: "login_rate_limited",
        message: "Too many failed login attempts. Try again later.",
        retryAfterSeconds,
      });
      return;
    }

    // 비밀번호를 확인하기 전에 먼저 실패로 세고, 맞으면 지운다: 한꺼번에 보낸 요청들이 확인을 기다리는 사이 제한을 넘지 못하게.
    loginThrottle.recordFailure(email);

    const user = await userRepository.getByEmail(email);
    const passwordMatches = await bcrypt.compare(password, user?.password || PLACEHOLDER_HASH);
    if (!user || !user.password || !passwordMatches) {
      res.status(401).json({ message: "Invalid email or password" });
      return;
    }
    loginThrottle.recordSuccess(email);

    const payload: JWTPayload = {
      id: user.id,
      email: user.email,
      userType: user.userType,
    };
    const token = jwt.sign(payload, JWT_SECRET, {
      expiresIn: JWT_EXPIRES_IN as any,
    });

    res.status(200).json({
      message: "Login successful",
      token,
      user: {
        id: user.id,
        email: user.email,
        userType: user.userType,
        createdAt: user.createdAt,
      },
    });
  } catch (error) {
    console.error("Login error:", error instanceof Error ? error.message : "unknown error");
    res.status(500).json({ message: "Internal server error" });
  }
}

export async function me(req: AuthenticatedRequest, res: Response): Promise<void> {
  try {
    if (!req.user) {
      res.status(401).json({ message: "Unauthorized" });
      return;
    }

    const user = await userRepository.getById(req.user.id);
    if (!user) {
      res.status(404).json({ message: "User not found" });
      return;
    }

    res.status(200).json({
      user: {
        id: user.id,
        email: user.email,
        userType: user.userType,
        createdAt: user.createdAt,
      },
    });
  } catch (error) {
    console.error("Fetch profile error:", error instanceof Error ? error.message : "unknown error");
    res.status(500).json({ message: "Internal server error" });
  }
}
