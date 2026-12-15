import { Component, Fragment } from 'react'

export default class ErrorBoundary extends Component {
  constructor(props) {
    super(props)
    this.state = { error: null, resetKey: 0 }
  }

  static getDerivedStateFromError(error) {
    return { error: error || new Error('未知錯誤') }
  }

  handleReset = () => {
    this.setState((prev) => ({ error: null, resetKey: prev.resetKey + 1 }))
  }

  render() {
    const { error, resetKey } = this.state
    const { label, children } = this.props

    if (error) {
      const message = error && typeof error === 'object' && 'message' in error && error.message
        ? String(error.message)
        : String(error || '未知錯誤')
      return (
        <section className="card error-boundary" role="alert">
          <div className="card-head">
            <h2>{label ? `${label}：這一區塊出錯了` : '這一區塊出錯了'}</h2>
            <div className="controls">
              <button type="button" onClick={this.handleReset}>重新載入此區塊</button>
            </div>
          </div>
          <p className="error">{message}</p>
        </section>
      )
    }

    return <Fragment key={resetKey}>{children}</Fragment>
  }
}
