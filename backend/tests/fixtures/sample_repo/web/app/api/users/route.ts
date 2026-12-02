// Next.js route handlers used by Aegis tests.
import { getServerSession } from 'next-auth'

export async function GET(req: Request) {
  return Response.json(await prisma.user.findMany())
}

export async function POST(req: Request) {
  const session = await getServerSession()
  return Response.json(await prisma.user.create({ data: {} }))
}
