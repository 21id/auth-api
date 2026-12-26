// Bun (or any TypeScript server) with the SDK. Works outside 21ID hosting too.
import { LaunchError, verifyLaunch } from "@21id/app/server";

Bun.serve({
  async fetch(request) {
    const { launchData } = (await request.json()) as { launchData: string };
    try {
      const claims = await verifyLaunch(launchData, { appId: process.env.APP_ID! });
      // Accept each claims.jti once, then start your own session for claims.sub.
      return Response.json({ sub: claims.sub, nickname: claims.nickname });
    } catch (error) {
      if (!(error instanceof LaunchError)) throw error;
      return Response.json({ error: error.code }, { status: 401 });
    }
  },
});
