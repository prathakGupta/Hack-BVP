// src/config/db.js
// Establishes and manages the MongoDB connection via Mongoose.

import mongoose from "mongoose";
import dns from "dns";

// Force Node.js to use Google Public DNS for SRV lookups.
// Many local/ISP DNS servers can't resolve MongoDB Atlas SRV records,
// causing ECONNREFUSED on _mongodb._tcp.*.mongodb.net lookups.
dns.setServers(["8.8.8.8", "8.8.4.4", "1.1.1.1"]);
/** @type {boolean} — true only after a successful mongoose.connect() */
export let dbReady = false;

const MAX_RETRIES = 5;
const BASE_DELAY  = 2000; // 2 seconds

const connectDB = async () => {
  const uri = process.env.MONGO_URI;

  if (!uri) {
    console.warn("[DB] MONGO_URI is not defined in .env — running without database (in-memory mode).");
    return;
  }

  for (let attempt = 1; attempt <= MAX_RETRIES; attempt++) {
    try {
      const conn = await mongoose.connect(uri, {
        serverSelectionTimeoutMS: 10000,  // 10s — generous for Atlas cold-start / DNS
        socketTimeoutMS: 45000,
        // bufferCommands defaults to true — mongoose will queue ops until
        // the connection is ready instead of throwing immediately.
      });

      dbReady = true;
      console.log(`[DB] MongoDB connected → ${conn.connection.host}`);
      break; // success — exit retry loop
    } catch (err) {
      dbReady = false;
      const delay = BASE_DELAY * Math.pow(2, attempt - 1);
      console.warn(`[DB] Attempt ${attempt}/${MAX_RETRIES} failed: ${err.message}`);

      if (attempt < MAX_RETRIES) {
        console.warn(`[DB] Retrying in ${delay / 1000}s…`);
        await new Promise((r) => setTimeout(r, delay));
      } else {
        console.warn("[DB] All retries exhausted. Server will continue without database — AI features still work.");
      }
    }
  }

  // Track connection state changes
  mongoose.connection.on("disconnected", () => {
    dbReady = false;
    console.warn("[DB] MongoDB disconnected — attempting reconnect…");
  });
  mongoose.connection.on("reconnected", () => {
    dbReady = true;
    console.log("[DB] MongoDB reconnected.");
  });
};

export default connectDB;