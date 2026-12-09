import { formatDate } from '../format'
import type { Report } from '../types'

/** Read-only report. Milestone 5 turns this into the editor. */
export default function ReportView({ report }: { report: Report }): React.JSX.Element {
  return (
    <>
      <div className="alert alert--warn">
        AI-generated draft: review it against the recording before relying on it.
        {report.generated_by === 'fake' && ' (Demo mode: no AI was used.)'}
      </div>

      <section className="report-section">
        <h3>Incident summary</h3>
        <p>{report.incident_summary}</p>
      </section>

      <section className="report-section">
        <h3>Key events</h3>
        {report.key_events.length === 0 ? (
          <p className="muted">No key events.</p>
        ) : (
          <table className="table">
            <tbody>
              {report.key_events.map((e, i) => (
                <tr key={i}>
                  <td className="muted">{e.time}</td>
                  <td>{e.description}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>

      <section className="report-section">
        <h3>Participants</h3>
        {report.participants.length === 0 ? (
          <p className="muted">No participants identified.</p>
        ) : (
          <ul className="participants">
            {report.participants.map((p, i) => (
              <li key={i}>
                <strong>{p.name_or_role}</strong>: {p.description}
              </li>
            ))}
          </ul>
        )}
      </section>

      <section className="report-section">
        <h3>Transcript</h3>
        <pre className="report-transcript">{report.transcript_text}</pre>
      </section>

      <p className="muted">
        Generated {formatDate(report.created_at)} by {report.generated_by}
        {report.updated_at && `, last edited ${formatDate(report.updated_at)}`}
      </p>
    </>
  )
}
