const TONE_CLASS = {
  up: 'chip-up',
  down: 'chip-down',
  ok: 'cl-done',
  bad: 'cl-blocked',
  caution: 'caution',
  waiting: 'waiting',
  neutral: '',
}

export default function Chip({ tone = 'neutral', className = '', children, ...rest }) {
  const toneCls = TONE_CLASS[tone] || ''
  const cls = ['chip', toneCls, className].filter(Boolean).join(' ')
  return (
    <span className={cls} {...rest}>
      {children}
    </span>
  )
}
