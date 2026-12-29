import type { Metadata } from "next";
import { previewMetadata, readSharedRecipe } from "./preview";
import SharedRecipeClient from "./SharedRecipeClient";

export const dynamic = "force-dynamic";

type Props = { params: Promise<{ token: string }> };

export async function generateMetadata({ params }: Props): Promise<Metadata> {
  const { token } = await params;
  return previewMetadata(await readSharedRecipe(token));
}

export default async function SharedRecipePage({ params }: Props) {
  const { token } = await params;
  const snapshot = await readSharedRecipe(token);
  return <SharedRecipeClient key={token} initial={{ token, snapshot }} />;
}
