package generations;

import client.RestAssuredClient;
import io.restassured.response.Response;
import org.testng.Assert;
import org.testng.annotations.BeforeClass;
import org.testng.annotations.Test;
import java.util.HashMap;

public class Booksv1book_title extends RestAssuredClient {

    @BeforeClass
    public void setupDatabase() {
        Response response = get("/createdb", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void getBookByTitleHappyPath() {
        Response response = get("/books/v1/bookTitle77", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertNotNull(response.jsonPath().getString("book_title"));
        Assert.assertNotNull(response.jsonPath().getString("owner"));
        Assert.assertNotNull(response.jsonPath().getString("secret"));
    }

    @Test
    public void getBookByTitleUnauthorized() {
        HashMap<String, Object> headers = new HashMap<>();
        headers.put("Authorization", "Bearer invalid_token");
        Response response = get("/books/v1/bookTitle77", null, headers, null);
        Assert.assertEquals(response.getStatusCode(), 401);
        Assert.assertEquals(response.jsonPath().getString("message"), "Invalid token. Please log in again.");
    }

    @Test
    public void getBookByTitleNotFound() {
        Response response = get("/books/v1/nonExistentBook", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 404);
        Assert.assertEquals(response.jsonPath().getString("message"), "Book not found!");
    }

    @Test
    public void getBookByTitleWithSpecialCharacters() {
        Response response = get("/books/v1/bookTitle@123", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertNotNull(response.jsonPath().getString("book_title"));
    }

    @Test
    public void getBookByTitleWithEmptyTitle() {
        Response response = get("/books/v1/", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 404);
        Assert.assertEquals(response.jsonPath().getString("message"), "Book not found!");
    }

    @Test
    public void getBookByTitleWithLongTitle() {
        String longTitle = "This is a very long book title that exceeds normal length and should be handled properly by the API";
        Response response = get("/books/v1/" + longTitle, null, null, null);
        Assert.assertEquals(response.getStatusCode(), 404);
        Assert.assertEquals(response.jsonPath().getString("message"), "Book not found!");
    }
}