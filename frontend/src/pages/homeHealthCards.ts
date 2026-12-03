import { Droplet, Heart, Zap } from "lucide-react";

import RecentGlucosePreview from "../components/RecentGlucosePreview";
import ConditionPreview from "../condition/ConditionPreview";
import StressPreview from "../stress/StressPreview";

export const homeHealthCards = [
  { id: "stress", title: "스트레스", icon: Zap, Preview: StressPreview, href: "/records/stress" },
  { id: "condition", title: "컨디션", icon: Heart, Preview: ConditionPreview, href: "/records/condition" },
  { id: "glucose", title: "혈당", icon: Droplet, Preview: RecentGlucosePreview, href: "/records/glucose" },
] as const;
