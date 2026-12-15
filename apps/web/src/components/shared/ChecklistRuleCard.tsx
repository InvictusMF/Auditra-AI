import { Camera, ImageSquare, Tag } from "@phosphor-icons/react";
import type { ChecklistRuleDto } from "@/lib/contracts-b2";
import { SeverityBadge, StatusBadge } from "@/components/ui/StatusBadge";
import { PrivateImage } from "@/components/shared/PrivateImage";

interface ChecklistRuleCardProps {
  rule: ChecklistRuleDto;
  index?: number;
  previewBadge?: boolean;
}

export function ChecklistRuleCard({
  rule,
  index,
  previewBadge = false,
}: ChecklistRuleCardProps) {
  return (
    <article className="space-y-3 rounded-lg border border-slate-200 bg-white p-4 shadow-xs">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0 space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            {index !== undefined && (
              <span className="font-mono text-xs font-semibold text-slate-500 tabular-nums">
                #{index + 1}
              </span>
            )}
            <h3 className="text-sm font-semibold text-slate-900">
              {rule.title}
            </h3>
            {previewBadge && <StatusBadge tone="info" label="Dealer View" />}
          </div>
          <div className="flex flex-wrap items-center gap-2 text-xs text-slate-600">
            <span className="inline-flex items-center gap-1">
              <Tag size={12} weight="bold" aria-hidden="true" />
              <span>{rule.category}</span>
            </span>
            <span className="font-mono text-slate-500">{rule.rule_id}</span>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          <SeverityBadge severity={rule.severity} />
          <StatusBadge tone="neutral" label={`Weight ${rule.weight}`} />
          {rule.na_eligible && <StatusBadge tone="info" label="N/A Eligible" />}
        </div>
      </div>

      <p className="text-sm leading-relaxed text-slate-700">{rule.criterion}</p>

      <div className="flex items-start gap-2 rounded-md border border-slate-200 bg-slate-50 px-3 py-2 text-xs text-slate-700">
        <Camera
          size={15}
          weight="bold"
          aria-hidden="true"
          className="mt-0.5 shrink-0 text-blue-600"
        />
        <div>
          <span className="font-semibold text-slate-900">Required view: </span>
          <span>{rule.required_view}</span>
        </div>
      </div>

      {rule.reference_image_id && (
        <div className="space-y-1.5 pt-1">
          <p className="inline-flex items-center gap-1.5 text-xs font-semibold text-slate-700">
            <ImageSquare size={14} weight="bold" aria-hidden="true" />
            <span>
              Approved Reference Standard
              {rule.reference_image_required ? " (Required)" : ""}
            </span>
          </p>
          <PrivateImage
            kind="reference"
            id={rule.reference_image_id}
            privateUrl={rule.reference_image_url}
            alt={`Approved reference example for ${rule.title}`}
            className="max-h-48 w-full rounded object-contain"
          />
        </div>
      )}
    </article>
  );
}
