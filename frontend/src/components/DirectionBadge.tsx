import { Badge } from "@/components/ui/badge";

interface DirectionBadgeProps {
  direction: "BUY" | "SELL" | "NONE";
}

const VARIANT_MAP = {
  BUY: "success",
  SELL: "destructive",
  NONE: "secondary",
} as const;

export function DirectionBadge({ direction }: DirectionBadgeProps) {
  return <Badge variant={VARIANT_MAP[direction]}>{direction}</Badge>;
}
