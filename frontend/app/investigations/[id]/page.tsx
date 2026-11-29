import { notFound } from "next/navigation";
import { Shell } from "@/components/shell";
import InvestigationWorkspace from "@/components/investigation-workspace";
import { isUUID } from "@/lib/investigation-api";

export default async function InvestigationPage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = await params;
  if (!isUUID(id)) notFound();
  return (
    <Shell workspace>
      <InvestigationWorkspace key={id.toLowerCase()} id={id.toLowerCase()} />
    </Shell>
  );
}
