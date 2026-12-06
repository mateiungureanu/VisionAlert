import { Link } from 'react-router-dom';

export default function DiscountFilterNotice({ userThreshold, subscriptions }) {
  const brandOverrides = subscriptions.filter(
    (subscription) => subscription.min_discount_percentage != null,
  ).length;
  if (!userThreshold && brandOverrides === 0) return null;

  const parts = [];
  if (userThreshold) {
    parts.push(
      `Vezi doar ofertele cu reducere de minim ${userThreshold}% (și cele fără reducere specificată).`,
    );
  }
  if (brandOverrides > 0) {
    parts.push(
      brandOverrides === 1
        ? 'Un brand are un prag propriu.'
        : `${brandOverrides} branduri au un prag propriu.`,
    );
  }

  return (
    <p className="filter-notice" role="note">
      {parts.join(' ')} <Link to="/settings">Modifică în Setări</Link>
    </p>
  );
}
