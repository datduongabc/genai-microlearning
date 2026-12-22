import { ConfirmHost } from "./components/ConfirmHost";
import { Toaster } from "./components/ui/sonner";
import { useEffect } from "react";
import { createBrowserRouter, createRoutesFromElements, Navigate, Route, RouterProvider, useLocation, useRouteError } from "react-router-dom";
import { AuthProvider } from "./auth/AuthContext";
import { useAuth } from "./auth/useAuth";
import { ErrorBoundary } from "./components/ErrorBoundary";
import { ProtectedRoute } from "./auth/ProtectedRoute";
import { RegisterPage } from "./pages/RegisterPage";
import { LoginPage } from "./pages/LoginPage";
import { LtiLaunchPage } from "./pages/LtiLaunchPage";
import { PageChange } from "./lib/pageChange";

const loadPrivacy = () => import("./pages/PrivacyPage");
const loadStudies = () => import("./pages/StudiesPage");
const loadModule = () => import("./pages/ModulePreviewPage");
const loadReview = () => import("./pages/ReviewSetEditorPage");
const loadFlashcards = () => import("./pages/FlashcardEditorPage");
const loadVideo = () => import("./pages/VideoEditorPage");
const loadAdmin = () => import("./pages/AdminPage");
const loadCourses = () => import("./pages/CoursesPage");
const loadCourse = () => import("./pages/CourseDetailPage");
const loadClassResults = () => import("./pages/ClassResultsPage");
const loadLearnerChat = () => import("./pages/LearnerChatPage");
const loadLearnFlashcards = () => import("./pages/LearnFlashcardsPage");
const loadLearnVideo = () => import("./pages/LearnVideoPage");
const loadLearnReview = () => import("./pages/LearnReviewPage");

// Route-level lazy: the router fetches a page's code before it leaves the current page, so the
// old page stays on screen meanwhile. A <Suspense> per route blanked the window instead.
const privacy = async () => ({ Component: (await loadPrivacy()).PrivacyPage });
const studies = async () => ({ Component: (await loadStudies()).StudiesPage });
const rating = async () => ({ Component: (await loadStudies()).BlindRatingPage });
// Every page behind a sign-in is split off, so /login and the LTI launch load only the router and auth.
// The Markdown renderer (with KaTeX) is about a third of the code and only the chat and module pages use it.
const admin = async () => ({ Component: (await loadAdmin()).AdminPage });
const courses = async () => ({ Component: (await loadCourses()).CoursesPage });
const course = async () => ({ Component: (await loadCourse()).CourseDetailPage });
const classResults = async () => ({ Component: (await loadClassResults()).ClassResultsPage });
const learnerChat = async () => ({ Component: (await loadLearnerChat()).LearnerChatPage });
const learnFlashcards = async () => ({ Component: (await loadLearnFlashcards()).LearnFlashcardsPage });
const learnVideo = async () => ({ Component: (await loadLearnVideo()).LearnVideoPage });
const learnReview = async () => ({ Component: (await loadLearnReview()).LearnReviewPage });
const modulePage = async () => ({ Component: (await loadModule()).ModulePreviewPage });
const reviewEditor = async () => ({ Component: (await loadReview()).ReviewSetEditorPage });
const flashcardEditor = async () => ({ Component: (await loadFlashcards()).FlashcardEditorPage });
const videoEditor = async () => ({ Component: (await loadVideo()).VideoEditorPage });

// The data router catches render errors itself; hand them on to ErrorBoundary, which knows the reload wording.
function RethrowRouteError(): never {
  throw useRouteError();
}

const PUBLIC_ROUTES = new Set(["/login", "/register", "/lti/launch", "/privacy"]);

// Prefetches only the chunks the signed-in role can open, and never while a public route such as
// /login is visible (including after pressing Back with an active session).
function RoutePrefetch() {
  const { token, user } = useAuth();
  const { pathname } = useLocation();
  useEffect(() => {
    if (!token || !user || PUBLIC_ROUTES.has(pathname)) return;
    const loaders = user.can_author === false
      ? [loadLearnerChat, loadLearnFlashcards, loadLearnVideo, loadLearnReview]
      : [
          loadCourses, loadCourse, loadClassResults, loadStudies, loadModule, loadReview, loadFlashcards, loadVideo,
          ...(user.is_admin ? [loadAdmin] : []),
        ];
    const prefetch = () => { for (const load of loaders) void load().catch(() => {}); };
    const timer = window.setTimeout(prefetch, 1500);
    return () => window.clearTimeout(timer);
  }, [token, user, pathname]);
  return null;
}

function RootLayout() {
  return (
    <>
      <RoutePrefetch />
      <PageChange />
    </>
  );
}

// A data router, so that an editor can ask before its unsaved edits are left (useBlocker).
const router = createBrowserRouter(createRoutesFromElements(
  <Route element={<RootLayout />} errorElement={<RethrowRouteError />}>
    <Route path="/login" element={<LoginPage />} />
    <Route path="/register" element={<RegisterPage />} />
    <Route path="/lti/launch" element={<LtiLaunchPage />} />
    <Route path="/privacy" lazy={privacy} />
    <Route element={<ProtectedRoute adminOnly />}>
      <Route path="/admin" lazy={admin} />
    </Route>
    <Route element={<ProtectedRoute />}>
      <Route path="/learn" lazy={learnerChat} />
      <Route path="/learn/:courseId" lazy={learnerChat} />
      <Route path="/learn/:courseId/flashcards/:setId" lazy={learnFlashcards} />
      <Route path="/learn/:courseId/videos/:videoId" lazy={learnVideo} />
      <Route path="/learn/:courseId/review/:setId" lazy={learnReview} />
    </Route>
    <Route element={<ProtectedRoute authorOnly />}>
      <Route path="/studies" lazy={studies} />
      <Route path="/studies/:studyId" lazy={rating} />
      <Route path="/studies/:studyId/items/:itemId" lazy={rating} />
      <Route path="/courses" lazy={courses} />
      <Route path="/courses/:courseId" lazy={course} />
      <Route path="/courses/:courseId/results" lazy={classResults} />
      <Route path="/modules/:moduleId" lazy={modulePage} />
      <Route path="/modules/:moduleId/review" lazy={reviewEditor} />
      <Route path="/flashcard-sets/:id" lazy={flashcardEditor} />
      <Route path="/videos/:id" lazy={videoEditor} />
    </Route>
    <Route path="*" element={<Navigate to="/courses" replace />} />
  </Route>,
));

// AuthProvider wraps the router: the routes need the session, and nothing in it needs the router.
function App() {
  return (
    <AuthProvider>
      <ErrorBoundary>
        <RouterProvider router={router} />
        <ConfirmHost />
        <Toaster position="bottom-right" closeButton />
      </ErrorBoundary>
    </AuthProvider>
  );
}

export default App;
