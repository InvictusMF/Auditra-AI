interface FormFieldProps {
  id: string;
  label: string;
  required?: boolean;
  helper?: string;
  error?: string | null;
  children: React.ReactNode;
}

export function FormField({
  id,
  label,
  required = false,
  helper,
  error,
  children,
}: FormFieldProps) {
  return (
    <div className="flex flex-col gap-1.5">
      <div className="flex items-center gap-1">
        <label
          htmlFor={id}
          className="text-sm font-medium text-slate-800"
        >
          {label}
        </label>
        {required && (
          <span className="text-rose-700 text-sm font-medium" aria-hidden="true">
            *
          </span>
        )}
      </div>
      {children}
      {helper && (
        <p id={`${id}-helper`} className="text-xs text-slate-600">
          {helper}
        </p>
      )}
      {error && (
        <p id={`${id}-error`} role="alert" className="text-xs font-medium text-rose-700">
          {error}
        </p>
      )}
    </div>
  );
}

export const INPUT_BASE_CLASS =
  "w-full min-h-[42px] rounded-md border border-slate-300 bg-white px-3 py-2 text-base text-slate-900 placeholder:text-slate-400 focus:border-blue-600 focus:outline-none focus:ring-2 focus:ring-blue-600/20 disabled:cursor-not-allowed disabled:bg-slate-100 disabled:text-slate-500 sm:text-sm";
