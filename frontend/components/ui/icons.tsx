import type { SVGProps } from 'react'

function Icon(props: SVGProps<SVGSVGElement>) {
  return (
    <svg
      viewBox="0 0 16 16"
      width="16"
      height="16"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.5"
      aria-hidden
      {...props}
    />
  )
}

export const CloseIcon = () => (
  <Icon>
    <path d="m4 4 8 8m0-8-8 8" />
  </Icon>
)
export const MenuIcon = () => (
  <Icon>
    <path d="M2.5 4.5h11m-11 3.5h11m-11 3.5h11" />
  </Icon>
)
export const ChevronIcon = ({ className }: { className?: string }) => (
  <Icon className={className} width="12" height="12">
    <path d="m4 6 4 4 4-4" strokeWidth="2" />
  </Icon>
)
export const MoreIcon = () => (
  <Icon fill="currentColor" stroke="none">
    <circle cx="3.5" cy="8" r="1.25" />
    <circle cx="8" cy="8" r="1.25" />
    <circle cx="12.5" cy="8" r="1.25" />
  </Icon>
)
export const UpIcon = () => (
  <Icon>
    <path d="m4 10 4-4 4 4" />
  </Icon>
)
export const DownIcon = () => (
  <Icon>
    <path d="m4 6 4 4 4-4" />
  </Icon>
)
export const BackIcon = () => (
  <Icon>
    <path d="M10 3.5 5.5 8l4.5 4.5" />
  </Icon>
)
export const FolderIcon = ({ className }: { className?: string }) => (
  <Icon className={className}>
    <path d="M2 4.25c0-.7.55-1.25 1.25-1.25h2.9l1.6 1.75h5c.7 0 1.25.55 1.25 1.25v5.75c0 .7-.55 1.25-1.25 1.25h-9.5C2.55 13 2 12.45 2 11.75Z" />
  </Icon>
)
export const FileIcon = ({ className }: { className?: string }) => (
  <Icon className={className}>
    <path d="M9 2H4.75c-.7 0-1.25.55-1.25 1.25v9.5c0 .7.55 1.25 1.25 1.25h6.5c.7 0 1.25-.55 1.25-1.25V5.5ZM9 2v3.5h3.5" />
  </Icon>
)
/** A link to a file or folder: a page with an arrow. */
export const FileLinkIcon = ({ className }: { className?: string }) => (
  <Icon className={className}>
    <path d="M9 2H4.75c-.7 0-1.25.55-1.25 1.25v9.5c0 .7.55 1.25 1.25 1.25h6.5c.7 0 1.25-.55 1.25-1.25V5.5ZM6.25 11 9.5 7.75M7 7.5h2.75v2.75" />
  </Icon>
)
/** A device, pipe or socket. */
export const DeviceIcon = ({ className }: { className?: string }) => (
  <Icon className={className}>
    <path d="M4 4h8v8H4ZM6.5 2v2m3-2v2m-3 8v2m3-2v2M2 6.5h2m-2 3h2m8-3h2m-2 3h2" />
  </Icon>
)
/** Left sidebar panel icon. */
export const SidebarLeftIcon = ({ className }: { className?: string }) => (
  <Icon className={className}>
    <rect x="2" y="2.5" width="12" height="11" rx="1.5" />
    <path d="M6 2.5v11" />
  </Icon>
)
