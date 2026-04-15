// server.js — AuraOS backend-node entry point
import "dotenv/config";
import express from "express";
import cors    from "cors";
import helmet  from "helmet";
import morgan  from "morgan";

import connectDB from "./src/config/db.js";
import { dbReady } from "./src/config/db.js";
import { globalErrorHandler } from "./src/middleware/errorHandler.js";
import mongoose from "mongoose";

import forgeRoutes    from "./src/routes/forge.js";
import shatterRoutes  from "./src/routes/shatter.js";
import stateRoutes    from "./src/routes/state.js";
import clinicalRoutes from "./src/routes/clinical.js";
import authRoutes     from "./src/routes/auth.js";
import adminRoutes    from "./src/routes/admin.js";

const app  = express();
const PORT = process.env.PORT || 5001;

app.use(helmet());
app.use(cors({
  origin: [
    process.env.FRONTEND_URL || "http://localhost:5173",
    "http://localhost:5173",
    "http://localhost:3000",
  ],
  methods: ["GET", "POST", "PUT", "DELETE","PATCH", "OPTIONS"],
  allowedHeaders: ["Content-Type", "Authorization"],
  credentials: true,
}));
app.use(express.json({ limit: "10mb" }));
app.use(express.urlencoded({ extended: true }));
app.use(morgan(process.env.NODE_ENV === "production" ? "combined" : "dev"));

// ── DB-guard middleware ─────────────────────────────────────────
// Returns a clear 503 for DB-dependent routes when Mongo is not connected,
// instead of letting mongoose throw cryptic 500 errors.
const requireDB = (req, res, next) => {
  if (mongoose.connection.readyState !== 1) {
    return res.status(503).json({
      success: false,
      error: "Database is currently unavailable. Please try again in a moment.",
    });
  }
  next();
};

app.get("/health", async (_, res) => {
  res.json({
    status: "ok",
    service: "aura-os-backend-node",
    database: mongoose.connection.readyState === 1 ? "connected" : "disconnected",
    timestamp: new Date().toISOString(),
    uptime: Math.floor(process.uptime()),
    memoryUsage: process.memoryUsage().rss,
  });
});

// DB-dependent routes get the guard middleware
app.use("/api/forge",    requireDB, forgeRoutes);
app.use("/api/shatter",  requireDB, shatterRoutes);
app.use("/api/state",    stateRoutes);           // state/init works without DB (fallback ID)
app.use("/api/clinical", requireDB, clinicalRoutes);
app.use("/api/auth",     requireDB, authRoutes);
app.use("/api/admin",    requireDB, adminRoutes);

app.use((req, res) => res.status(404).json({ success: false, error: `Route not found: ${req.method} ${req.path}` }));
app.use(globalErrorHandler);

const start = async () => {
  await connectDB();
  app.listen(PORT, "0.0.0.0", () => {
    console.log(`\n🧠 AuraOS backend-node on http://0.0.0.0:${PORT}`);
    console.log(`   Clinical API: http://0.0.0.0:${PORT}/api/clinical\n`);
  });
};

start().catch(err => { console.error("Fatal:", err); process.exit(1); });
export default app;